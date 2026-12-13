"""
Handles each message the bot answers: saves it, asks the chat model for a
reply (with recent history, memory and tools), sends it and saves it.

All state lives in the database, through Store. Memory is one markdown
summary per person (public and private). New facts are appended to it in two
ways: the chat model calls the remember tool while replying, and every few
messages a background job reads the channel's new messages and picks out
facts about each person in them. Every few facts, another background job
rewrites the whole summary with them merged in.
"""
from __future__ import annotations

import asyncio
import traceback
from collections.abc import Awaitable, Callable, Coroutine
import datetime

from discord import Message

from db.data_models import Channel, Msg, User
from db.store import Store
from services.llm_service import LLMService
from tools.account_tools import AccountTools
from tools.combined_tools import CombinedTools
from tools.memory_tools import MemoryTools, clean_fact, strip_account_lines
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


def parse_facts(reply: str) -> list[str]:
    """
    The facts in the extraction model's reply: each "- " line, cleaned the
    same way as the remember tool's. Anything else (a heading, a sentence,
    NONE) is ignored, as is a fact that's empty, too long or repeated.
    """
    facts: list[str] = []
    for line in reply.splitlines():
        line = line.strip()
        if not line.startswith(("-", "*", "•")):
            continue
        try:
            fact = clean_fact(line)
        except ValueError:
            continue
        if fact != "NONE" and fact not in facts:
            facts.append(fact)
    return facts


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
        extraction_prompt: str,
        max_history: int = 50,
        rewrite_after: int = 5,
        memory_max_chars: int = 2000,
        extract_after: int = 10,
        extract_batch: int = 40,
        max_facts_per_person: int = 10,
    ) -> None:
        if not 0 < extract_after <= extract_batch:
            raise ValueError(
                f"extract_after ({extract_after}) must be between 1 and extract_batch ({extract_batch})"
            )
        self.store = store
        self.chat_llm = chat_llm
        self.memory_llm = memory_llm        # extracts and rewrites memory: no tools, low temperature
        self.chat_prompt = chat_prompt      # instructions for the chat model (prompts/general_chat.md)
        # Instructions for rewriting a person's memory (prompts/memory_consolidation.md)
        self.memory_prompt = memory_prompt
        # Instructions for picking facts out of a conversation (prompts/memory_extraction.md)
        self.extraction_prompt = extraction_prompt
        self.max_history = max_history      # how many recent messages the model sees
        self.rewrite_after = rewrite_after          # rewrite a memory once this many facts were added
        self.memory_max_chars = memory_max_chars    # how long a rewritten summary may be
        # Read a channel for facts once it has this many unread messages from people...
        self.extract_after = extract_after
        # ...reading at most this many messages (the bot's included) at a time
        self.extract_batch = extract_batch
        # Most facts saved for one person from one batch, in case the model lists everything
        self.max_facts_per_person = max_facts_per_person
        # One lock per channel, so messages in a channel are handled one at a
        # time, in order, while different channels don't wait on each other.
        self._locks: dict[int, asyncio.Lock] = {}
        # Jobs running in the background (memory extraction and rewrites).
        # asyncio only keeps weak references to tasks, so they're held here.
        self._background_tasks: set[asyncio.Task] = set()
        # Memories being rewritten right now, as (user_id, public), so the
        # same memory is never rewritten twice at once
        self._rewriting: set[tuple[int, bool]] = set()
        # Channels being read for facts right now, so a channel is never read
        # twice at once (both would read the same messages)
        self._extracting: set[int] = set()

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
        self._extract_memories_if_needed(channel)
        self._rewrite_memory_if_needed(user, public=not channel.is_dm)

    def _extract_memories_if_needed(self, channel: Channel) -> None:
        """
        Starts reading the channel's new messages for facts in the background
        once extract_after messages from people haven't been read, unless
        that's already running. Doesn't wait for it.
        """
        if channel.channel_id in self._extracting:
            return
        if self.store.count_unextracted(channel.channel_id) < self.extract_after:
            return
        # Marked here, not inside the job, like rewrites
        self._extracting.add(channel.channel_id)
        self._run_in_background(self.extract_memories(channel))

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

    async def generate_reply(self, channel: Channel, user: User, msg: Msg) -> tuple[str, list[str]]:
        """
        The bot's reply to the latest message in the channel, from the chat
        model, given the recent history and what it remembers about the user.
        Also returns any finished reports the tools built while replying, to
        be posted after the reply exactly as they are.

        The model gets its instructions plus the memory as the system message,
        and the history as one transcript (the format the prompt describes),
        which keeps it clear who said what in a busy channel.
        """
        instructions = self.chat_prompt.format(current_date=datetime.datetime.now())

        # Private memory comes from DMs, so it's only used in DMs
        memory = self.store.get_memory(user.user_id, public=not channel.is_dm)
        # Any trading-account line saved before the guard existed is never shown:
        # the model must look account data up, not quote a stale copy
        remembered = strip_account_lines(memory.content) if memory is not None else ""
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
        memory_tools = MemoryTools(self.store, user.user_id, public=not channel.is_dm)
        account_tools = AccountTools(self.store, user.user_id)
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

    # --- Background jobs -----------------------------------------------------

    async def extract_memories(self, channel: Channel) -> None:
        """
        Reads the channel's oldest unread messages (up to extract_batch) and
        appends the new facts about each person who wrote one to their memory:
        public in a server channel, private in a DM. Then marks the messages
        as read, and starts a rewrite for anyone whose memory now needs one.

        People are done one at a time, so the chat model isn't kept waiting
        behind several calls at once. If any of them fails (e.g. Ollama is
        down), the messages stay unread and the batch is tried again after
        the next message. Facts already saved for the others may then be
        saved twice, and the rewrite merges them.
        """
        try:
            batch = self.store.unextracted_messages(channel.channel_id, self.extract_batch)
            if not batch:
                return
            public = not channel.is_dm
            # Excluded messages (e.g. trading-account talk) are never read for
            # facts, but the cursor still moves past them below
            readable = [m for m in batch if not m.exclude_from_memory]
            # Each person once, in the order they first spoke
            author_ids = list(dict.fromkeys(m.author_id for m in readable if not m.from_bot))

            failed = False
            for author_id in author_ids:
                try:
                    await self._extract_for(author_id, readable, public)
                except Exception:
                    failed = True
                    print(f"Memory extraction for user {author_id} failed:")
                    traceback.print_exc()
            if failed:
                return

            self.store.set_extraction_cursor(channel.channel_id, batch[-1].discord_id)

            for author_id in author_ids:
                user = self.store.get_user(author_id)
                if user is not None:
                    self._rewrite_memory_if_needed(user, public)
        finally:
            # Even if it fails, so this channel can be read next time
            self._extracting.discard(channel.channel_id)

    async def _extract_for(self, author_id: int, batch: list[Msg], public: bool) -> int:
        """
        Asks the memory model for new facts about one person in the batch and
        appends them to their memory. Returns how many were saved.
        """
        # Their name as of their last message in the batch
        name = next(m.author_name for m in reversed(batch) if m.author_id == author_id)
        memory = self.store.get_memory(author_id, public)
        remembered = memory.content if memory is not None and memory.content else "(nothing yet)"

        request = (
            f"Name: {name}\n\n"
            f"# Already remembered\n{remembered}\n\n"
            f"# Conversation\n{format_transcript(batch, person_id=author_id)}"
        )
        reply = await self.memory_llm.chat([
            {"role": "system", "content": self.extraction_prompt},
            {"role": "user", "content": request},
        ])

        facts = parse_facts(reply)[: self.max_facts_per_person]
        for fact in facts:
            self.store.append_memory_fact(author_id, public, fact)
        if facts:
            print(f"Memory extraction saved {len(facts)} fact(s) for {name}")
        return len(facts)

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
            # Trading-account lines never survive a rewrite, even ones saved
            # before the guard existed. Compared against current without them
            # too, so dropping them isn't mistaken for a broken, shrunken reply.
            if summary:
                summary = strip_account_lines(summary)
            problem = self._summary_problem(summary, strip_account_lines(current))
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
