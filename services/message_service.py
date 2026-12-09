"""
Handles each message the bot answers: saves it, asks the chat model for a
reply (with recent history, memory and tools), sends it and saves it.

All state lives in the database, through Store. Memory is one markdown
summary per person (public and private): the chat model appends new facts to
it with the remember tool, and every few facts a background job rewrites the
whole summary with those facts merged in.
"""
from __future__ import annotations

import asyncio
import traceback
from collections.abc import Awaitable, Callable, Coroutine

from discord import Message

from db.db_classes import Channel, Msg, User
from db.store import Store
from services.combined_tools import CombinedTools
from services.llm_service import LLMService
from services.memory_tools import MemoryTools
from utils.transcript import format_transcript

# A function that posts text to the channel and returns the sent message.
# The bot passes it in, so this service never needs the Discord client itself.
Send = Callable[[str], Awaitable[Message]]


def clean_summary(reply: str) -> str | None:
    """
    The memory model's reply as a summary: "" if it said nothing is worth
    keeping (NONE), None if it gave no reply at all. A ``` fence around the
    whole reply, which models often add to markdown, is removed.
    """
    text = reply.strip()
    if text.startswith("```") and text.endswith("```"):
        text = text.removeprefix("```").removesuffix("```")
        text = text.removeprefix("markdown").strip()
    if not text:
        return None
    return "" if text == "NONE" else text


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
        memory_llm: LLMService,
        chat_prompt: str,
        memory_prompt: str,
        max_history: int = 50,
        rewrite_after: int = 5,
        memory_max_chars: int = 2000,
    ) -> None:
        self.store = store
        self.chat_llm = chat_llm
        self.memory_llm = memory_llm        # rewrites memory: no tools, low temperature
        self.chat_prompt = chat_prompt      # instructions for the chat model (prompts/general_chat.md)
        # Instructions for rewriting a person's memory (prompts/memory_consolidation.md)
        self.memory_prompt = memory_prompt
        self.max_history = max_history      # how many recent messages the model sees
        self.rewrite_after = rewrite_after          # rewrite a memory once this many facts were added
        self.memory_max_chars = memory_max_chars    # how long a rewritten summary may be
        # One lock per channel, so messages in a channel are handled one at a
        # time, in order, while different channels don't wait on each other.
        self._locks: dict[int, asyncio.Lock] = {}
        # Jobs running in the background (memory rewrites).
        # asyncio only keeps weak references to tasks, so they're held here.
        self._background_tasks: set[asyncio.Task] = set()
        # Memories being rewritten right now, as (user_id, public), so the
        # same memory is never rewritten twice at once
        self._rewriting: set[tuple[int, bool]] = set()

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

        # After the lock, so the next message in this channel doesn't wait
        self._rewrite_memory_if_needed(user, public=not channel.is_dm)

    def _rewrite_memory_if_needed(self, user: User, public: bool) -> None:
        """
        Starts rewriting the user's public or private memory in the background
        once rewrite_after facts have been added to it, unless that's already
        running. Doesn't wait for it.
        """
        key = (user.user_id, public)
        if key in self._rewriting:
            return
        memory = self.store.get_memory(user.user_id, public)
        if memory is None or memory.new_facts < self.rewrite_after:
            return
        # Marked here, not inside the job: a message arriving before the job
        # starts would otherwise start a second one
        self._rewriting.add(key)
        self._run_in_background(self.rewrite_memory(user, public))

    async def generate_reply(self, channel: Channel, user: User, msg: Msg) -> str:
        """
        The bot's reply to the latest message in the channel, from the chat
        model, given the recent history and what it remembers about the user.

        The model gets its instructions plus the memory as the system message,
        and the history as one transcript (the format the prompt describes),
        which keeps it clear who said what in a busy channel.
        """
        instructions = self.chat_prompt

        # Private memory comes from DMs, so it's only used in DMs
        memory = self.store.get_memory(user.user_id, public=not channel.is_dm)
        if memory is not None and memory.content:
            instructions += f"\n\n# What you remember about {user.display_name}\n{memory.content}"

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

        # The chat model's own tools (the MCP server's), plus the memory tool
        # bound to this person and this kind of memory. Built here, for this
        # reply only, so the model can never choose whose memory it writes.
        memory_tools = MemoryTools(self.store, user.user_id, public=not channel.is_dm)
        tools = CombinedTools(self.chat_llm.tools, memory_tools)

        reply = await self.chat_llm.chat(
            [
                {"role": "system", "content": instructions},
                {"role": "user", "content": request},
            ],
            tools=tools,
        )

        names: set[str] = {m.author_name for m in history if not m.from_bot}
        return strip_speaker_prefix(reply, names)

    # --- Background jobs -----------------------------------------------------

    async def rewrite_memory(self, user: User, public: bool) -> None:
        """
        Rewrites the user's public or private memory into one clean summary,
        with the facts added since the last rewrite merged in. Run in the
        background by _rewrite_memory_if_needed, which marks it in _rewriting first.

        If the model's reply doesn't look right, the memory is left as it was
        and the rewrite is tried again after the user's next message.
        """
        try:
            memory = self.store.get_memory(user.user_id, public)
            if memory is None:
                return
            # What's being rewritten. Facts added while the model works are
            # kept by replace_memory, below the new summary.
            current = memory.content

            request = (
                f"Name: {user.display_name}\n"
                f"Length: under {self.memory_max_chars} characters\n\n"
                f"# Current memory\n{current}"
            )
            reply = await self.memory_llm.chat([
                {"role": "system", "content": self.memory_prompt},
                {"role": "user", "content": request},
            ])

            summary = clean_summary(reply)
            problem = self._summary_problem(summary, current)
            if problem:
                print(f"Memory rewrite for {user.display_name} not saved: {problem}")
                return
            self.store.replace_memory(user.user_id, public, rewritten_from=current, summary=summary)
        finally:
            # Even if it fails, so this memory can be rewritten next time
            self._rewriting.discard((user.user_id, public))

    def _summary_problem(self, summary: str | None, current: str) -> str | None:
        """Why a rewritten summary shouldn't replace current, or None if it's fine."""
        if summary is None:
            return "the reply was empty"
        # A rewrite merges and trims, so it can grow a little, but not much
        # past the limit, and never by much on top of what it was given
        if len(summary) > max(self.memory_max_chars * 1.5, len(current) * 1.2):
            return f"it's {len(summary)} characters, too long"
        # Losing most of a long memory in one go is more likely a broken reply
        # than a good summary
        if len(current) > 500 and len(summary) < len(current) * 0.2:
            return f"it's {len(summary)} characters, down from {len(current)}"
        return None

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
