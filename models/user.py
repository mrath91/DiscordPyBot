from __future__ import annotations
import json
import os
from pathlib import Path


class User:
    """
    A person the bot has talked to: who they are and what it remembers about them.

    public_memory and private_memory are the contents of memory.md and
    private.md. Public memory comes from server channels and can be used
    anywhere; private memory comes from DMs and is only used in DMs.

    This class only holds data. Loading and saving is done by the store.
    """

    def __init__(
        self,
        user_id: str,
        username: str | None = None,
        display_name: str | None = None,
        aliases: list[str] | None = None,
        public_memory: str = "",
        private_memory: str = "",
    ) -> None:
        
        self.user_id = user_id              # Discord user ID
        self.username = username            # Unique Discord handle, e.g. "miles_a"
        self.display_name = display_name    # Name shown in chat right now
        # Names they used before. A default of [] would be shared by every
        # User, so each one gets its own new list here.
        self.aliases = aliases if aliases is not None else []
        self.public_memory = public_memory
        self.private_memory = private_memory

    def __repr__(self) -> str:
        return f"User({self.name}, id={self.user_id})"

    def __eq__(self, other: object) -> bool:
        """Two users are equal if every field matches."""
        if not isinstance(other, User):
            return NotImplemented
        return vars(self) == vars(other)

    @property
    def name(self) -> str:
        """The best name to call them: display name, else username, else ID."""
        return self.display_name or self.username or self.user_id

    # --- Identity ------------------------------------------------------------

    def update_identity(self, username: str, display_name: str) -> bool:
        """
        Records their current username and display name. A display name they
        are moving away from is added to aliases.

        Returns True if anything changed, so the caller knows to save.
        """
        changed = False

        if username != self.username:
            self.username = username
            changed = True

        if display_name != self.display_name:
            if self.display_name and self.display_name not in self.aliases:
                self.aliases.append(self.display_name)
            # If they've switched back to an old name, it's current again, not an alias
            if display_name in self.aliases:
                self.aliases.remove(display_name)
            self.display_name = display_name
            changed = True

        return changed

    # --- Memory --------------------------------------------------------------

    def get_memory(self, private: bool) -> str:
        """Their private memory if private is True, otherwise their public memory."""
        return self.private_memory if private else self.public_memory

    def set_memory(self, text: str, private: bool) -> None:
        """Replaces their private memory if private is True, otherwise their public memory."""
        if private:
            self.private_memory = text
        else:
            self.public_memory = text

    # --- Saving and loading --------------------------------------------------

    def to_dict(self) -> dict:
        """
        The profile as a JSON-ready dict (profile.json). Memory is left out:
        the store saves it to memory.md and private.md, so it stays easy to
        read and edit by hand.
        """
        return {
            "user_id": self.user_id,
            "username": self.username,
            "display_name": self.display_name,
            "aliases": self.aliases,
        }

    @classmethod
    def from_dict(cls, data: dict, public_memory: str = "", private_memory: str = "") -> User:
        """
        Builds a User from a profile saved by to_dict, plus their memory text.

        Also reads the old profile format, {"user": ..., "aliases": [...]},
        where the ID was under "user" and the last alias was the current name.
        """
        if "user_id" in data:
            display_name = data.get("display_name")
            aliases = list(data.get("aliases", []))
        else:  # old format
            old_aliases = list(data.get("aliases", []))
            display_name = old_aliases[-1] if old_aliases else None
            aliases = old_aliases[:-1]

        return cls(
            user_id=data.get("user_id") or data["user"],
            username=data.get("username"),
            display_name=display_name,
            aliases=aliases,
            public_memory=public_memory,
            private_memory=private_memory,
        )

    @classmethod
    def save(cls, user: User, profile_path: str, memory_path: str, private_memory_path: str) -> None:
        profile_dir = Path(profile_path).parent
        profile_dir.mkdir(parents=True, exist_ok=True)

        with open(profile_path, "w", encoding="utf-8") as f:
            json.dump(user.to_dict(), f, ensure_ascii=False, indent=4)

        with open(memory_path, "w", encoding="utf-8") as f:
            f.write(user.public_memory)

        with open(private_memory_path, "w", encoding="utf-8") as f:
            f.write(user.private_memory)
