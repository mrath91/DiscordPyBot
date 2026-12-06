from __future__ import annotations
import json

from models.msg import Msg


class Channel:
    """
    A server channel or a DM, and the messages sent in it.

    This class only holds data. Loading and saving is done by the store.
    """

    def __init__(
        self,
        channel_id: str,
        is_dm: bool = False,
        chat_history: list[Msg] | None = None,
    ) -> None:
        
        self.channel_id = channel_id        # Discord channel ID
        self.is_dm = is_dm                  # True for a DM, False for a server channel
        # Oldest first. A default of [] would be shared by every Channel,
        # so each one gets its own new list here.
        self.chat_history = chat_history if chat_history is not None else []

    def __repr__(self) -> str:
        kind = "DM" if self.is_dm else "channel"
        return f"Channel({kind} {self.channel_id}, {len(self.chat_history)} messages)"

    def __eq__(self, other: object) -> bool:
        """Two channels are equal if every field matches."""
        if not isinstance(other, Channel):
            return NotImplemented
        return vars(self) == vars(other)

    # --- History -------------------------------------------------------------

    def add_message(self, msg: Msg) -> None:
        """Adds a message to the end of the history."""
        self.chat_history.append(msg)

    def recent(self, count: int) -> list[Msg]:
        """The last `count` messages, oldest first."""
        return self.chat_history[-count:] if count > 0 else []

    def clear_history(self) -> None:
        """Clears all messages from the history."""
        self.chat_history.clear()

    def remove_messages(self, count: int) -> None:
        """Removes the first `count` messages from the history."""
        if count > 0:
            del self.chat_history[:count-1]

    # --- Saving and loading --------------------------------------------------

    def to_dict(self) -> dict:
        """A JSON-ready dict, including every message."""
        return {
            "channel_id": self.channel_id,
            "is_dm": self.is_dm,
            "chat_history": [msg.to_dict() for msg in self.chat_history],
        }

    @classmethod
    def from_dict(cls, data: dict) -> Channel:
        """Builds a Channel saved by to_dict."""
        return cls(
            channel_id=data["channel_id"],
            is_dm=data.get("is_dm", False),
            chat_history=[Msg.from_dict(m) for m in data.get("chat_history", [])],
        )

    @classmethod
    def save(cls, channel: Channel, path: str) -> None:
        """Saves a Channel to a JSON file at the given path."""
        with open(path, "w", encoding="utf-8") as f:
            json.dump(channel.to_dict(), f, ensure_ascii=False, indent=4)

    @classmethod
    def load(cls, path: str) -> Channel:
        """Loads a Channel from a JSON file at the given path."""
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return cls.from_dict(data)
