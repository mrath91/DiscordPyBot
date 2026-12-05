import re

from discordpybot import config
from discordpybot.agents.base import Agent, load_prompt
from discordpybot.memory import Conversation, User, format_transcript

# The transcript shows the bot's lines as "Bot (to Name): ...", and models
# sometimes copy that onto their reply. Strip it if they do.
_BOT_PREFIX = re.compile(r"^\s*Bot(\s*\([^)]*\))?\s*:\s*")


class ChatAgent(Agent):
    """Writes the bot's replies, using the channel's recent messages and the speaker's memory."""

    def __init__(self) -> None:
        super().__init__(model=config.CHAT_MODEL, system_prompt=load_prompt("chat"))

    async def reply(self, convo: Conversation, speaker: User) -> str:
        """
        Returns a reply to the conversation, which ends with the speaker's new
        message. Only the speaker's memory is included: that keeps the prompt
        small and avoids bringing up facts about people not in the exchange.
        """
        reply = await self.run(
            [{"role": "user", "content": self._request(convo, speaker)}],
            context=self._context(convo, speaker),
        )
        return _BOT_PREFIX.sub("", reply, count=1)

    @staticmethod
    def _request(convo: Conversation, speaker: User) -> str:
        """
        The whole conversation as one message: earlier messages as a labelled
        transcript, then the latest message and who sent it. Sending each
        person's message as a separate "user" turn makes models treat everyone
        as one person, so facts get credited to the wrong people.
        """
        # If compaction is behind (e.g. the memory model failed), still send
        # the model a bounded amount of history.
        recent = convo.history[-config.MAX_CHAT_HISTORY_LENGTH:]
        earlier, latest = recent[:-1], recent[-1]
        name = latest["name"]

        parts = []
        if earlier:
            parts.append(
                "Earlier messages in this conversation, oldest first. Each line "
                "starts with the name of the person who wrote it:\n"
                f"{format_transcript(earlier)}"
            )
        parts.append(f"Latest message, from {name}:\n{latest['content']}")
        parts.append(
            f"Write your reply to {name}. Anything said by someone other than "
            f"{name} was said by that person, not by {name}."
        )
        return "\n\n".join(parts)

    @staticmethod
    def _context(convo: Conversation, speaker: User) -> str:
        if convo.is_dm:
            lines = [f"This is a private direct message conversation with {speaker.display_name}."]
        else:
            lines = [
                "This is a Discord server channel, so several people may be talking.",
                f"You are replying to the latest message, from {speaker.display_name}.",
            ]
        if speaker.username:
            lines.append(f"Their Discord username is {speaker.username}.")
        others = [a for a in speaker.aliases if a != speaker.display_name]
        if others:
            lines.append(f"They have also gone by: {', '.join(others)}.")

        if speaker.user_memory.strip():
            lines.append(
                f"\nWhat you remember about {speaker.display_name} "
                f"(about them only, not other people in the channel):\n{speaker.user_memory.strip()}"
            )
        # private.md is only used in DMs, so nothing said privately comes up in public
        if convo.is_dm and speaker.private_memory.strip():
            lines.append(
                f"\nWhat {speaker.display_name} has told you in private DMs "
                f"(never mention these in server channels):\n{speaker.private_memory.strip()}"
            )
        return "\n".join(lines)
