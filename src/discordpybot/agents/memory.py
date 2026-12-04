from discordpybot import config
from discordpybot.agents.base import Agent, load_prompt
from discordpybot.memory.user import KEEP_RECENT_MESSAGES, User


class MemoryAgent(Agent):
    """
    Keeps each user's memory.md up to date by folding their oldest chat
    messages into it, then removing those messages from the history.
    """

    def __init__(self) -> None:
        super().__init__(model=config.MEMORY_MODEL, system_prompt=load_prompt("memory"))
        # Users currently being compacted, so one user is never compacted twice at once
        self._in_progress: set[str] = set()

    async def compact(self, user: User) -> None:
        """
        If the user's history is long enough, summarizes all but the most
        recent messages into their memory and removes them. Messages are only
        removed after the new memory has been written, so a model failure
        loses nothing; it is retried after their next message.
        """
        if user.user in self._in_progress or not user.needs_compaction:
            return
        self._in_progress.add(user.user)
        try:
            count = len(user.chat_history) - KEEP_RECENT_MESSAGES
            old_messages = user.chat_history[:count]

            new_memory = await self.run([{
                "role": "user",
                "content": (
                    f"Current memory:\n{user.user_memory.strip() or '(empty)'}\n\n"
                    f"Conversation to fold in:\n{self._transcript(user, old_messages)}"
                ),
            }])
            if not new_memory:
                return  # don't replace memory with nothing

            user.user_memory = new_memory
            # Only this agent removes messages, and new ones are only added at
            # the end, so the first `count` messages are still the ones we read.
            del user.chat_history[:count]
            user.save()
        finally:
            self._in_progress.discard(user.user)

    @staticmethod
    def _transcript(user: User, messages: list[dict]) -> str:
        speaker = {"user": user.display_name, "assistant": "Bot"}
        return "\n".join(f"{speaker.get(m['role'], m['role'])}: {m['content']}" for m in messages)
