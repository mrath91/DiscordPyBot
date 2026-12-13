"""
Handles each message the bot answers: saves it, asks the chat model for a
reply (with recent history, memory and tools), sends it and saves it.

All state lives in the database, through Store. Keeping memory up to date
is MemoryService's job: this service only shows the model what's
remembered, gives it the remember tool, and tells MemoryService when a
reply is done.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import datetime

from discord import Message

from db.data_models import Channel, Msg, User
from db.store import Store
from services.llm_service import LLMService
from services.memory_service import MemoryService
from tools.account_tools import AccountTools
from tools.combined_tools import CombinedTools
from utils.transcript import format_transcript

# A function that posts text to the channel and returns the sent message.
# The bot passes it in, so this service never needs the Discord client itself.
Send = Callable[[str], Awaitable[Message]]


def strip_speaker_prefix(reply: str, names: set[str]) -> str:
    """
    Removes a "Name:", "Bot:" or "Bot (to Name):" the model sometimes starts
    its reply with, copying the transcript format. Only names from the
    conversation count, so a reply like "Note: ..." or a link is left alone.
    """
    reply = reply.strip()
    speaker, colon, rest = reply.partition(":")
    speaker = speaker.strip()
    is_speaker = speaker in names or speaker == "Bot" or (
        speaker.startswith("Bot (to ") and speaker.endswith(")")
    )
    return rest.strip() if colon and is_speaker else reply


class MessageService:
    """
    Handles each message the bot has decided to respond to:

        Save -> Lock -> Reply -> Save the reply

    All state lives in the database (through Store), so nothing is kept in
    memory between messages except the locks.
    """
    def __init__(
        self,
        store: Store,
        chat_llm: LLMService,
        memory: MemoryService,
        chat_prompt: str,
        max_history: int = 50,
        starting_cash_cents: int = 10_000_000,
        short_margin: float = 1.5,
    ) -> None:
        self.store = store
        self.chat_llm = chat_llm
        self.memory = memory                # keeps each person's memory up to date
        self.chat_prompt = chat_prompt      # instructions for the chat model (prompts/general_chat.md)
        self.max_history = max_history      # how many recent messages the model sees
        # Handed to each reply's AccountTools: a new account's cash, and the short margin
        self.starting_cash_cents = starting_cash_cents
        self.short_margin = short_margin
        # One lock per channel, so messages in a channel are handled one at a
        # time, in order, while different channels don't wait on each other.
        self._locks: dict[int, asyncio.Lock] = {}

    def _lock_for(self, channel_id: int) -> asyncio.Lock:
        if channel_id not in self._locks:
            self._locks[channel_id] = asyncio.Lock()
        return self._locks[channel_id]

    # --- Saving Discord messages ---------------------------------------------
    # The only two methods that read discord.py objects. If you later move
    # saving into bot.py, these two are what move.

    def _save_incoming(self, message: Message) -> tuple[Channel, User, Msg]:
        """Saves the channel, the author and the message; returns their rows."""
        channel = self.store.get_or_create_channel(
            channel_id=message.channel.id,
            is_dm=message.guild is None,        # a DM has no server
            guild_id=message.guild.id if message.guild else None,
            channel_name=getattr(message.channel, "name", None),    # DMs have no name
        )
        user = self.store.get_or_create_user(
            user_id=message.author.id,
            username=message.author.name,
            display_name=message.author.display_name,
        )
        msg = self.store.add_message(
            discord_id=message.id,
            channel_id=channel.channel_id,
            author_id=user.user_id,
            author_name=message.author.display_name,
            # clean_content turns raw mentions like <@1234> into readable @Name
            content=message.clean_content,
            sent_at=message.created_at,
        )
        return channel, user, msg

    def _save_reply(self, sent: Message, reply: str, channel: Channel, user: User, exclude_from_memory: bool) -> Msg:
        """
        Saves the bot's reply. sent is the last piece posted (a long reply is
        split); reply is the full text, which is what gets saved.
        """
        bot = self.store.get_or_create_user(
            user_id=sent.author.id,
            username=sent.author.name,
            display_name=sent.author.display_name,
        )
        return self.store.add_message(
            discord_id=sent.id,
            channel_id=channel.channel_id,
            author_id=bot.user_id,
            author_name=sent.author.display_name,
            content=reply,
            from_bot=True,
            reply_to_id=user.user_id,
            sent_at=sent.created_at,
            exclude_from_memory=exclude_from_memory,
        )

    # --- Handling a message --------------------------------------------------

    async def handle(self, message: Message, send: Send) -> None:
        """
        Saves the message, replies with send, and saves the reply.

        Replying happens inside the channel's lock, sending included, so
        replies go out in the same order as the messages they answer.
        """
        # Saved before the lock: there's no await before it, so messages are
        # saved in the order they arrived, and a message is kept even if
        # replying fails.
        channel, user, msg = self._save_incoming(message)

        async with self._lock_for(channel.channel_id):
            # Show "Bot is typing..." until the reply has been sent
            async with message.channel.typing():
                reply, reports, mem_exclude = await self.generate_reply(channel, user, msg)
                # An account tool ran: keep the incoming message out of memory too
                if mem_exclude:
                    self.store.mem_exclude_true(msg.discord_id)
                sent = await send(reply)
                # Reports the tools built (e.g. the account summary) go out as is,
                # after the reply, so their layout never depends on the model
                for report in reports:
                    await send(report)
            # Only a placeholder for the report is saved: its numbers go out of
            # date, and the model must look them up again rather than reuse them
            saved = reply + ("\n[Posted the account report]" if reports else "")
            self._save_reply(sent, saved, channel, user, mem_exclude)

        # After the lock, so the next message in this channel doesn't wait
        self.memory.after_reply(channel, user)

    async def generate_reply(self, channel: Channel, user: User, msg: Msg) -> tuple[str, list[str], bool]:
        """
        The bot's reply to the latest message in the channel, from the chat
        model, given the recent history and what it remembers about the user.
        Also returns any finished reports the tools built while replying, to
        be posted after the reply exactly as they are, and whether an account
        tool ran (so the exchange is kept out of memory).

        The model gets its instructions plus the memory as the system message,
        and the history as one transcript (the format the prompt describes),
        which keeps it clear who said what in a busy channel.
        """
        instructions = self.chat_prompt.format(
            current_date=datetime.datetime.now(),
            # The account rules, from config, so the prompt always matches what the tools enforce
            starting_cash=f"${self.starting_cash_cents / 100:,.0f}",
            short_margin=f"{self.short_margin:.0%}",
        )

        # Private memory comes from DMs, so it's only used in DMs
        remembered = self.memory.remembered(user, public=not channel.is_dm)
        if remembered.strip():
            instructions += f"\n\n# What you remember about {user.display_name}\n{remembered}"

        # Ends at msg: messages saved while this one waited for the lock came
        # later, and are answered in their own turn. msg is always included,
        # so there's always a latest.
        history = self.store.recent_messages(
            channel.channel_id, self.max_history, up_to=msg.discord_id
        )
        # The newest message is shown on its own and named as the one to
        # answer; otherwise the model may answer an earlier message again.
        *earlier, latest = history
        if earlier:
            instructions += f"\n\n# Conversation so far\n{format_transcript(earlier)}"

        request = (
            f"Latest message, from {latest.author_name}:\n{latest.content}\n\n"
            f"Write your reply to {latest.author_name}."
        )

        # The chat model's own tools (stocks, time, NFL), plus the memory tool
        # bound to this person and this kind of memory, and the account tools
        # bound to this person. Built here, for this reply only, so the model
        # can never choose whose memory it writes or whose account it trades in.
        memory_tools = self.memory.tools_for(user.user_id, public=not channel.is_dm)
        account_tools = AccountTools(
            self.store, user.user_id,
            starting_cash_cents=self.starting_cash_cents, short_margin=self.short_margin,
        )
        tools = CombinedTools(self.chat_llm.tools, memory_tools, account_tools)

        reply = await self.chat_llm.chat(
            [
                {"role": "system", "content": instructions},
                {"role": "user", "content": request},
            ],
            tools=tools,
        )

        names: set[str] = {m.author_name for m in history if not m.from_bot}
        return strip_speaker_prefix(reply, names), account_tools.reports, account_tools.mem_exclude
