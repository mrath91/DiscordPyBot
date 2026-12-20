"""
Keeps each person's memory up to date, in the background, while the bot
chats.

Memory is one markdown summary per person (public and private). New facts are
appended to it in two ways: the chat model calls the remember tool while
replying (see tools_for), and every few messages a background job reads the
channel's new messages and picks out facts about each person in them. Every
few facts, another background job rewrites the whole summary with them
merged in.

MessageService uses three methods: remembered (what to show the chat model),
tools_for (the per-reply remember tool) and after_reply (starts any jobs
that are due). Everything else is internal.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine

from db.data_models import Channel, Msg, User
from db.store import Store
from services.llm_service import LLMService
from tools.memory_tools import MemoryTools, clean_fact, strip_account_lines
from utils.transcript import format_transcript

log = logging.getLogger(__name__)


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


def parse_facts(reply: str, max_fact_length: int) -> list[str]:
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
            fact = clean_fact(line, max_fact_length)
        except ValueError:
            continue
        if fact != "NONE" and fact not in facts:
            facts.append(fact)
    return facts


class MemoryService:
    """
    Extracts facts from conversations and rewrites memory summaries, both as
    background jobs, never more than one at a time per channel or memory.
    """
    def __init__(
        self,
        store: Store,
        memory_llm: LLMService,
        memory_prompt: str,
        extraction_prompt: str,
        fact_style: str = "",
        rewrite_after: int = 5,
        memory_max_chars: int = 2000,
        extract_after: int = 10,
        extract_batch: int = 40,
        max_facts_per_person: int = 10,
        max_fact_length: int = 300,
    ) -> None:
        if not 0 < extract_after <= extract_batch:
            raise ValueError(
                f"extract_after ({extract_after}) must be between 1 and extract_batch ({extract_batch})"
            )
        self.store = store
        self.memory_llm = memory_llm        # extracts and rewrites memory: no tools, low temperature
        # Instructions for rewriting a person's memory (prompts/memory_consolidation.md)
        self.memory_prompt = memory_prompt
        # Instructions for picking facts out of a conversation (prompts/memory_extraction.md)
        self.extraction_prompt = extraction_prompt
        # How a fact is worded (prompts/shared/fact_style.md), for the remember tool
        self.fact_style = fact_style
        self.rewrite_after = rewrite_after          # rewrite a memory once this many facts were added
        self.memory_max_chars = memory_max_chars    # how long a rewritten summary may be
        # Read a channel for facts once it has this many unread messages from people...
        self.extract_after = extract_after
        # ...reading at most this many messages (the bot's included) at a time
        self.extract_batch = extract_batch
        # Most facts saved for one person from one batch, in case the model lists everything
        self.max_facts_per_person = max_facts_per_person
        self.max_fact_length = max_fact_length      # longest single fact saved, in characters
        # Jobs running in the background (memory extraction and rewrites).
        # asyncio only keeps weak references to tasks, so they're held here.
        self._background_tasks: set[asyncio.Task] = set()
        # Memories being rewritten right now, as (user_id, public), so the
        # same memory is never rewritten twice at once
        self._rewriting: set[tuple[int, bool]] = set()
        # Channels being read for facts right now, so a channel is never read
        # twice at once (both would read the same messages)
        self._extracting: set[int] = set()

    # --- Used by MessageService ----------------------------------------------

    def remembered(self, user: User, public: bool) -> str:
        """
        What the chat model is shown about the user: their public or private
        memory, or "" if there's none. Private memory comes from DMs, so
        callers pass public=False only in DMs.
        """
        memory = self.store.get_memory(user.user_id, public)
        # Any trading-account line saved before the guard existed is never shown:
        # the model must look account data up, not quote a stale copy
        return strip_account_lines(memory.content) if memory is not None else ""

    def tools_for(self, user_id: int, public: bool) -> MemoryTools:
        """The remember tool for one reply, bound to this person and this kind of memory."""
        return MemoryTools(
            self.store, user_id, public=public,
            max_fact_length=self.max_fact_length, fact_style=self.fact_style,
        )

    def after_reply(self, channel: Channel, user: User) -> None:
        """
        Starts, in the background, whatever upkeep is now due: reading the
        channel for facts, and rewriting the user's memory. Doesn't wait.
        """
        self._extract_memories_if_needed(channel)
        self._rewrite_memory_if_needed(user, public=not channel.is_dm)

    # --- Starting background jobs --------------------------------------------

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
                    log.exception("Memory extraction for user %s failed", author_id)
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

        facts = parse_facts(reply, self.max_fact_length)[: self.max_facts_per_person]
        for fact in facts:
            self.store.append_memory_fact(author_id, public, fact)
        if facts:
            log.info("Memory extraction saved %d fact(s) for %s", len(facts), name)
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
                log.warning("Memory rewrite for %s not saved: %s", user.display_name, problem)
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
        """Starts a job without waiting for it; any error it raises is logged."""
        task = asyncio.create_task(job)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_task_done)

    def _background_task_done(self, task: asyncio.Task) -> None:
        self._background_tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("Background task failed", exc_info=task.exception())
