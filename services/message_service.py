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
from datetime import datetime, tzinfo
import logging

from discord import Message

from bot import Send
from db.data_models import Channel, Msg, User
from db.store import Store
from services.account_service import AccountService
from services.llm_service import LLMService
from services.memory_service import MemoryService
from tools.chat_tools import ChatTools
from tools.combined_tools import CombinedTools
from tools.stock_tools import StockTools
from utils.skills import Skill
from utils.transcript import format_transcript

log = logging.getLogger(__name__)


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
        accounts: AccountService,
        chat_prompt: str,
        max_history: int = 50,
        timezone: tzinfo | None = None,
        skills: list[Skill] | None = None,
        chat_search_results: int = 6,
    ) -> None:
        self.store = store
        self.chat_llm = chat_llm
        self.memory = memory                # keeps each person's memory up to date
        self.accounts = accounts            # the trading game's rules and tools
        self.chat_prompt = chat_prompt      # instructions for the chat model (prompts/general_chat.md)
        self.max_history = max_history      # how many recent messages the model sees
        # The timezone the model is told the date and time in (None: the machine's own)
        self.timezone = timezone
        # Extra instructions added only to replies that need them (skills/)
        self.skills = skills or []
        # Most messages one chat search returns (ChatTools)
        self.chat_search_results = chat_search_results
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
                try:
                    reply, reports, mem_exclude = await self.generate_reply(channel, user, msg)
                except Exception:
                    log.exception("Error generating reply")
                    reply = "Whoa. Looks like my brain got scrambled there for a minute."
                    reports = []
                    mem_exclude = True
                # An account tool ran, or the reply failed: keep the incoming
                # message out of memory too
                if mem_exclude:
                    self.store.mem_exclude_true(msg.discord_id)
                sent = await send(reply)
                # Reports the tools built (e.g. the account summary) go out as is,
                # after the reply, so their layout never depends on the model.
                # One failing doesn't stop the rest.
                posted: list[str] = []
                for placeholder, chunks in reports:
                    try:
                        for chunk in chunks:
                            await send(chunk)
                        posted.append(placeholder)
                    except Exception:
                        log.exception("Error sending a report")
            # Only a placeholder for each report is saved: its numbers go out of
            # date, and the model must look them up again rather than reuse them
            saved = "\n".join([reply, *posted])
            self._save_reply(sent, saved, channel, user, mem_exclude)

        # After the lock, so the next message in this channel doesn't wait
        self.memory.after_reply(channel, user)

    async def generate_reply(
        self, channel: Channel, user: User, msg: Msg,
    ) -> tuple[str, list[tuple[str, list[str]]], bool]:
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
        # Ends at msg: messages saved while this one waited for the lock came
        # later, and are answered in their own turn. msg is always included,
        # so there's always a latest.
        history = self.store.recent_messages(
            channel.channel_id, self.max_history, up_to=msg.discord_id
        )
        # The newest message is shown on its own and named as the one to
        # answer; otherwise the model may answer an earlier message again.
        *earlier, latest = history

        values = {
            # e.g. "Monday, December 14, 2026, 17:05 PST". astimezone(None) is the machine's own zone.
            "current_date": datetime.now().astimezone(self.timezone).strftime("%A, %B %d, %Y, %H:%M %Z"),
            # The account rules, so the prompt always matches what the tools enforce
            **self.accounts.prompt_values(),
        }
        instructions = self.chat_prompt.format(**values)

        skills = self._skills_for(latest, earlier)
        if skills:
            log.info("Skills for this reply: %s", ", ".join(skill.name for skill in skills))
        for skill in skills:
            instructions += "\n\n" + skill.instructions.format(**values)

        # Private memory comes from DMs, so it's only used in DMs
        remembered = self.memory.remembered(user, public=not channel.is_dm)
        if remembered.strip():
            instructions += f"\n\n# What you remember about {user.display_name}\n{remembered}"

        if earlier:
            instructions += f"\n\n# Conversation so far\n{format_transcript(earlier)}"

        request = (
            f"Latest message, from {latest.author_name}:\n{latest.content}\n\n"
            f"Write your reply to {latest.author_name}."
        )

        # The chat model's own tools (time, NFL, web search), plus tools built
        # for this reply only: stock tools, chat search bound to this channel,
        # the memory tool bound to this person and this kind of memory, and the
        # account tools bound to this person. So the model can never choose
        # which channel it searches, whose memory it writes or whose account it
        # trades in.
        memory_tools = self.memory.tools_for(user.user_id, public=not channel.is_dm)
        account_tools = self.accounts.tools_for(user.user_id)
        # Per reply too: the history tool leaves its table behind for this reply to post
        stock_tools = StockTools()
        # Bound to this channel, so the model can only search the conversation
        # it's in, and to this message, so the question doesn't find itself
        chat_tools = ChatTools(
            self.store, channel.channel_id, before=msg.discord_id,
            timezone=self.timezone, max_results=self.chat_search_results,
        )
        tools = CombinedTools(self.chat_llm.tools, stock_tools, chat_tools, memory_tools, account_tools)

        reply = await self.chat_llm.chat(
            [
                {"role": "system", "content": instructions},
                {"role": "user", "content": request},
            ],
            tools=tools,
        )

        names: set[str] = {m.author_name for m in history if not m.from_bot}
        # Each report with the placeholder saved in its place (see handle)
        reports = []
        if stock_tools.reports:
            reports.append(("[Posted price history tables]", stock_tools.reports))
        if account_tools.reports:
            reports.append(("[Posted the account report]", account_tools.reports))
        return strip_speaker_prefix(reply, names), reports, account_tools.mem_exclude

    def _skills_for(self, latest: Msg, earlier: list[Msg]) -> list[Skill]:
        """
        The skills this reply needs: those whose triggers appear in the latest
        message, or in the bot's last reply in the channel, so a follow-up like
        "do that again" keeps the skill the last reply used.
        """
        text = latest.content
        last_bot_reply = next((m for m in reversed(earlier) if m.from_bot), None)
        if last_bot_reply is not None:
            text += "\n" + last_bot_reply.content
        return [skill for skill in self.skills if skill.matches(text)]
