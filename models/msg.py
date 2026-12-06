from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Only for type hints: models never need discord at runtime
    import discord


class Msg:
    """
    One message in a channel, written by a person or by the bot.

    author_name is the name the author had when they sent it. It is never
    updated, so old transcripts stay accurate after someone changes their name.
    """

    def __init__(
        self,
        author_id: str | None,
        author_name: str,
        content: str,
        reply_to_id: str | None = None,
        reply_to_name: str | None = None,
        discord_id: str | None = None,
        sent_at: datetime | None = None,
    ) -> None:
        
        self.author_id = author_id          # Discord user ID, or None if the bot wrote it
        self.author_name = author_name      # Name at the time it was sent
        self.content = content
        self.reply_to_id = reply_to_id      # Bot messages: ID of the person it answered
        self.reply_to_name = reply_to_name  # Bot messages: their name at the time
        self.discord_id = discord_id        # ID of the original Discord message, if any
        self.sent_at = sent_at

    def __repr__(self) -> str:
        who = "Bot" if self.from_bot else f"{self.author_name} ({self.author_id})"
        return f"Msg({who}: {self.content!r})"

    def __eq__(self, other: object) -> bool:
        """Two messages are equal if every field matches."""
        if not isinstance(other, Msg):
            return NotImplemented
        return vars(self) == vars(other)

    @property
    def from_bot(self) -> bool:
        return self.author_id is None

    # --- Creating messages ---------------------------------------------------

    @classmethod
    def from_discord(cls, message: discord.Message) -> Msg:
        """A person's message, converted from the discord.py object."""
        return cls(
            author_id=str(message.author.id),
            author_name=message.author.display_name,
            # clean_content turns raw mentions like <@1234> into readable @Name
            content=message.clean_content,
            discord_id=str(message.id),
            sent_at=message.created_at,
        )

    @classmethod
    def bot_reply(cls, content: str, reply_to_id: str, reply_to_name: str, bot_name: str = "Bot") -> Msg:
        """One of the bot's replies, noting who it was answering."""
        return cls(
            author_id=None,
            author_name=bot_name,
            content=content,
            reply_to_id=reply_to_id,
            reply_to_name=reply_to_name,
        )

    # --- Saving and loading --------------------------------------------------

    def to_dict(self) -> dict:
        """A JSON-ready dict. Empty optional fields are left out."""
        data = {
            "author_id": self.author_id,
            "author_name": self.author_name,
            "content": self.content,
            "reply_to_id": self.reply_to_id,
            "reply_to_name": self.reply_to_name,
            "discord_id": self.discord_id,
            "sent_at": self.sent_at.isoformat() if self.sent_at else None,
        }
        return {k: v for k, v in data.items() if v is not None or k == "author_id"}

    @classmethod
    def from_dict(cls, data: dict) -> Msg:
        """
        Loads a message saved by to_dict. Also reads the old history format,
        {"role": "user" | "assistant", "name": ..., "reply_to": ...}, so
        existing channel files keep working.
        """
        if "role" in data:  # old format
            is_bot = data["role"] == "assistant"
            return cls(
                author_id=None if is_bot else data.get("author_id"),
                author_name="Bot" if is_bot else data.get("name", "Unknown"),
                content=data.get("content", ""),
                reply_to_id=data.get("reply_to_id"),
                reply_to_name=data.get("reply_to"),
            )

        sent_at = data.get("sent_at")
        return cls(
            author_id=data.get("author_id"),
            author_name=data["author_name"],
            content=data["content"],
            reply_to_id=data.get("reply_to_id"),
            reply_to_name=data.get("reply_to_name"),
            discord_id=data.get("discord_id"),
            sent_at=datetime.fromisoformat(sent_at) if sent_at else None,
        )
