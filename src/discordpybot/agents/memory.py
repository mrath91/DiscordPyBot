from discordpybot import config
from discordpybot.agents.base import Agent, load_prompt
from discordpybot.memory import Conversation, MemoryManager, User, format_transcript


class MemoryAgent(Agent):
    """
    Keeps people's memory up to date. When a channel's history gets long, it
    folds the oldest messages into the memory of each person who spoke in
    them, then removes those messages from the channel.

    Messages from server channels go into memory.md; messages from DMs go
    into private.md.
    """

    def __init__(self) -> None:
        super().__init__(model=config.MEMORY_MODEL, system_prompt=load_prompt("memory"))
        # Channels currently being compacted, so a channel is never compacted twice at once
        self._in_progress: set[str] = set()

    async def compact(self, convo: Conversation, manager: MemoryManager) -> None:
        """
        If the channel's history is long enough, updates the memory of everyone
        who spoke in all but the most recent messages, then removes those
        messages. Messages are only removed once every update has succeeded, so
        a model failure loses nothing; it is retried after the next message.
        """
        if convo.channel_id in self._in_progress or not convo.needs_compaction:
            return
        self._in_progress.add(convo.channel_id)
        try:
            count = len(convo.history) - config.KEEP_RECENT_MESSAGES
            old_messages = convo.history[:count]

            # Everyone who spoke in these messages, in order of first appearance
            author_ids = dict.fromkeys(m["author_id"] for m in old_messages if m["role"] == "user")
            for author_id in author_ids:
                user = manager.get_user(author_id)
                # Each person gets the transcript with their own lines marked
                transcript = format_transcript(old_messages, focus_id=author_id)
                await self.update_memory(user, transcript, private=convo.is_dm, manager=manager)

            # Only this agent removes messages, and new ones are only added at
            # the end, so the first `count` messages are still the ones we read.
            del convo.history[:count]
            convo.save()
        finally:
            self._in_progress.discard(convo.channel_id)

    async def update_memory(self, user: User, transcript: str, private: bool, manager: MemoryManager) -> None:
        """
        Folds a conversation transcript into one person's memory.md (or
        private.md if private is True). The transcript should come from
        format_transcript with focus_id set to this person, so their lines are
        marked. Keeps their memory unchanged if the model returns nothing.
        """
        # Their memory may be updated from several channels at once; the lock
        # stops one update from overwriting another.
        async with manager.memory_lock(user.user):
            current = user.get_memory(private)
            username = f" (Discord username: {user.username})" if user.username else ""
            new_memory = await self.run([{
                "role": "user",
                "content": (
                    f"Person whose memory you are updating: {user.display_name}{username}\n"
                    f"In the conversation, their messages are marked \"(this person)\", and "
                    f"the bot's replies to them \"(to ..., this person)\". Every other "
                    f"line was written by, or to, someone else.\n\n"
                    f"Their current memory:\n{current.strip() or '(empty)'}\n\n"
                    f"Conversation to fold in:\n{transcript}"
                ),
            }])
            if new_memory:
                user.set_memory(new_memory, private)
