from discordpybot import config
from discordpybot.agents.base import Agent, load_prompt
from discordpybot.memory.user import MAX_CHAT_HISTORY_LENGTH, User


class ChatAgent(Agent):
    """Writes the bot's replies, using the user's memory and recent chat history."""

    def __init__(self) -> None:
        super().__init__(model=config.CHAT_MODEL, system_prompt=load_prompt("chat"))

    async def reply(self, user: User) -> str:
        """Returns a reply to the user's conversation, which ends with their new message."""
        # If compaction is behind (e.g. the memory model failed), still send
        # the model a bounded amount of history.
        recent = user.chat_history[-MAX_CHAT_HISTORY_LENGTH:]
        return await self.run(recent, context=self._about(user))

    @staticmethod
    def _about(user: User) -> str:
        lines = [f"You are talking to {user.display_name}."]
        if user.username:
            lines.append(f"Their Discord username is {user.username}.")
        if len(user.aliases) > 1:
            lines.append(f"They have also gone by: {', '.join(user.aliases[:-1])}.")
        if user.user_memory.strip():
            lines.append(f"What you remember about them:\n{user.user_memory.strip()}")
        return "\n".join(lines)
