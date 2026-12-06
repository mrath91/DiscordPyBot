from __future__ import annotations

from datetime import datetime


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
        from_bot: bool = False,
        reply_to_id: str | None = None,
        reply_to_name: str | None = None,
        discord_id: str | None = None,
        sent_at: datetime | None = None,
    ) -> None:
        self.author_id = author_id          # Discord user ID (None in some old bot messages)
        self.author_name = author_name      # Name at the time it was sent
        self.content = content
        self.from_bot = from_bot            # True if a bot (normally this one) wrote it
        self.reply_to_id = reply_to_id      # Bot messages: ID of the person it answered
        self.reply_to_name = reply_to_name  # Bot messages: their name at the time
        self.discord_id = discord_id        # ID of the Discord message, if any
        self.sent_at = sent_at

    def __repr__(self) -> str:
        who = "Bot" if self.from_bot else f"{self.author_name} ({self.author_id})"
        return f"Msg({who}: {self.content!r})"

    def __eq__(self, other: object) -> bool:
        """Two messages are equal if every field matches."""
        if not isinstance(other, Msg):
            return NotImplemented
        return vars(self) == vars(other)

    # --- Saving and loading --------------------------------------------------

    def to_dict(self) -> dict:
        """A JSON-ready dict. Empty optional fields are left out."""
        data = {
            "author_id": self.author_id,
            "author_name": self.author_name,
            "content": self.content,
            "from_bot": self.from_bot,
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
                from_bot=is_bot,
                reply_to_id=data.get("reply_to_id"),
                reply_to_name=data.get("reply_to"),
            )

        sent_at = data.get("sent_at")
        return cls(
            author_id=data.get("author_id"),
            author_name=data["author_name"],
            content=data["content"],
            # Messages saved before from_bot existed marked the bot with author_id None
            from_bot=data.get("from_bot", data.get("author_id") is None),
            reply_to_id=data.get("reply_to_id"),
            reply_to_name=data.get("reply_to_name"),
            discord_id=data.get("discord_id"),
            sent_at=datetime.fromisoformat(sent_at) if sent_at else None,
        )
