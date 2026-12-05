import json
from pathlib import Path

from discordpybot import config
from discordpybot.memory.storage import write_atomic
from discordpybot.memory.user import User


class Conversation:
    """
    The recent messages in one channel or DM, from everyone in it. A DM is
    just a channel with two people in it, so both work the same way.

    Each message is stored as:
        {"role": "user", "author_id": "...", "name": "Miles", "content": "..."}
        {"role": "assistant", "reply_to_id": "...", "reply_to": "Miles", "content": "..."}   (the bot)

    Older bot messages may have no reply_to fields.
    """

    def __init__(self, channel_id: str, is_dm: bool, history: list[dict] | None = None) -> None:
        self.channel_id = channel_id
        # DMs feed private.md; server channels feed memory.md
        self.is_dm = is_dm
        self.history = history if history is not None else []

    @property
    def folder(self) -> Path:
        """Folder holding this channel's files: data/channels/<channel_id>/"""
        return config.CHANNELS_DIR / self.channel_id

    @property
    def history_path(self) -> Path:
        return self.folder / "history.json"

    @property
    def needs_compaction(self) -> bool:
        """True when history is long enough for the memory agent to summarize."""
        return len(self.history) > config.MAX_CHAT_HISTORY_LENGTH

    def add_user_message(self, author: User, content: str) -> None:
        """Appends a message from a person and saves."""
        self.history.append({
            "role": "user",
            "author_id": author.user,
            "name": author.display_name,
            "content": content,
        })
        self.save()

    def add_bot_message(self, content: str, reply_to: User) -> None:
        """Appends one of the bot's replies, noting who it was answering, and saves."""
        self.history.append({
            "role": "assistant",
            "reply_to_id": reply_to.user,
            "reply_to": reply_to.display_name,
            "content": content,
        })
        self.save()

    def load(self) -> None:
        """Loads this channel's history from disk, if it exists."""
        if self.history_path.exists():
            data = json.loads(self.history_path.read_text(encoding="utf-8"))
            self.history = data.get("history", [])

    def save(self) -> None:
        """Writes this channel's history to disk."""
        write_atomic(
            self.history_path,
            json.dumps({"channel_id": self.channel_id, "is_dm": self.is_dm, "history": self.history}, indent=2),
        )


def format_transcript(messages: list[dict], focus_id: str | None = None) -> str:
    """
    Formats stored messages as one 'Name: text' line each, with the bot's
    replies shown as 'Bot (to Name): text' so it's clear who each was for.

    Every person's message is labelled with who wrote it, so the model can
    tell people apart. (Sending each message as its own "user" turn makes
    models treat everyone as one person.)

    If focus_id is given, that person's messages, and the bot's replies to
    them, are marked "(this person)", by ID rather than by name, so it works
    even if their name has changed or matches someone else's.
    """
    lines = []
    for m in messages:
        if m["role"] == "user":
            mark = " (this person)" if focus_id and m.get("author_id") == focus_id else ""
            lines.append(f"{m['name']}{mark}: {m['content']}")
        elif m.get("reply_to"):
            mark = ", this person" if focus_id and m.get("reply_to_id") == focus_id else ""
            lines.append(f"Bot (to {m['reply_to']}{mark}): {m['content']}")
        else:
            lines.append(f"Bot: {m['content']}")
    return "\n".join(lines)
