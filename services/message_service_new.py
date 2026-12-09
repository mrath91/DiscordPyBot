"""
The database version of MessageService. Replaces message_service.py once
handle() and generate_reply() are filled in.

What's gone, compared with message_service.py, and why:
- FileService, the in-memory self.users / self.channels dicts, and
  get_channel() / get_user(): Store does all of that now.
- models/ (Channel, User, Msg) and to_msg(): the db rows replace them.
- Compaction (compact_channel, _update_memory, the user locks): the history
  is now a rolling window read from the database, so nothing needs folding
  away. Memory will be written by the model through tools instead (see the
  TODO at the bottom).
"""
from __future__ import annotations

import asyncio
import traceback
from collections.abc import Awaitable, Callable, Coroutine

from discord import Message

from db.db_classes import Channel, Msg, User
from db.store import Store
from services.llm_service import LLMService
from utils.transcript import format_db_transcript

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

    # TODO: when you swap this in, __main__.py passes only these four. Drop
    # files=, memory= and compact_count= there, and the FileService and
    # MemoryService it builds for them.
    def __init__(
        self,
        store: Store,
        chat_llm: LLMService,
        chat_prompt: str,
        max_history: int = 50,
    ) -> None:
        self.store = store
        self.chat_llm = chat_llm
        self.chat_prompt = chat_prompt      # instructions for the chat model (prompts/general_chat.md)
        self.max_history = max_history      # how many recent messages the model sees
        # One lock per channel, so messages in a channel are handled one at a
        # time, in order, while different channels don't wait on each other.
        self._locks: dict[int, asyncio.Lock] = {}
        # Jobs running in the background (e.g. memory consolidation later).
        # asyncio only keeps weak references to tasks, so they're held here.
        self._background_tasks: set[asyncio.Task] = set()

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

    def _save_reply(self, sent: Message, reply: str, channel: Channel, user: User) -> Msg:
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
                reply = await self.generate_reply(channel, user, msg)
                sent = await send(reply)
            self._save_reply(sent, reply, channel, user)

    async def generate_reply(self, channel: Channel, user: User, msg: Msg) -> str:
        """
        The bot's reply to the latest message in the channel, from the chat
        model, given the recent history and what it remembers about the user.

        The model gets its instructions plus the memory as the system message,
        and the history as one transcript (the format the prompt describes),
        which keeps it clear who said what in a busy channel.
        """
        instructions = self.chat_prompt

        # Private memory comes from DMs, so it's only used in DMs. Each line
        # shows its id, which the memory tools use to update or delete it.
        memory_lines = self.store.memory_lines(user.user_id, public=not channel.is_dm)
        if memory_lines:
            memory = "\n".join(f"[{line.id}] {line.content}" for line in memory_lines)
            instructions += f"\n\n# What you remember about {user.display_name}\n{memory}"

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
            instructions += f"\n\n# Conversation so far\n{format_db_transcript(earlier)}"

        request = (
            f"Latest message, from {latest.author_name}:\n{latest.content}\n\n"
            f"Write your reply to {latest.author_name}."
        )

        reply = await self.chat_llm.chat([
            {"role": "system", "content": instructions},
            {"role": "user", "content": request},
        ])

        names: set[str] = {m.author_name for m in history if not m.from_bot}
        return strip_speaker_prefix(reply, names)

    # --- Memory tools (later) -------------------------------------------------
    # TODO: tools the chat model can call to remember things, bound to the
    # current user, e.g. remember(text) -> store.add_memory(user.user_id,
    # public, text), plus update and delete by line id. Build them per reply
    # inside generate_reply, so user and public come from code, never from
    # the model. Write the plain version above first.

    # --- Background jobs -----------------------------------------------------
    # Not used yet. Kept for memory consolidation: a job that tidies a user's
    # memory lines in the background without making the reply wait.

    def _run_in_background(self, job: Coroutine) -> None:
        """Starts a job without waiting for it; any error it raises is printed."""
        task = asyncio.create_task(job)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_task_done)

    def _background_task_done(self, task: asyncio.Task) -> None:
        self._background_tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            print("Background task failed:")
            traceback.print_exception(task.exception())
