import json
from pathlib import Path

from discordpybot import config
from discordpybot.memory.storage import write_atomic


class User:
    """
    A person: who they are and what the bot remembers about them. Their recent
    conversations live in Conversation, one per channel or DM.
    """

    def __init__(
        self,
        user: str,
        username: str | None = None,
        aliases: list[str] | None = None,
        user_memory: str = "",
        private_memory: str = "",
    ) -> None:
        # Discord user ID
        self.user = user
        # Current Discord username (unique handle)
        self.username = username
        # Every display name / server nickname seen for this user, oldest first
        self.aliases = aliases if aliases is not None else []
        # Facts learned in server channels (memory.md). Used everywhere.
        self.user_memory = user_memory
        # Facts learned in DMs (private.md). Only used in DMs, so nothing said
        # privately is brought up in a public channel.
        self.private_memory = private_memory

    @property
    def folder(self) -> Path:
        """Folder holding this user's files: data/users/<user>/"""
        return config.USERS_DIR / self.user

    @property
    def profile_path(self) -> Path:
        """Who this user is: ID, current username and display-name aliases."""
        return self.folder / "profile.json"

    @property
    def memory_path(self) -> Path:
        return self.folder / "memory.md"

    @property
    def private_memory_path(self) -> Path:
        return self.folder / "private.md"

    @property
    def display_name(self) -> str:
        """The most recent display name seen, falling back to username or ID."""
        return self.aliases[-1] if self.aliases else (self.username or self.user)

    def get_memory(self, private: bool) -> str:
        """memory.md, or private.md if private is True."""
        return self.private_memory if private else self.user_memory

    def set_memory(self, text: str, private: bool) -> None:
        """Replaces memory.md, or private.md if private is True, and saves."""
        if private:
            self.private_memory = text
        else:
            self.user_memory = text
        self.save()

    def update_identity(self, username: str, display_name: str) -> None:
        """
        Records the user's current username, and makes their display name the
        last of their aliases (adding it, or moving it there if they've used it
        before), so display_name is always the name they're using now.
        Saves only if something changed.
        """
        changed = False
        if username != self.username:
            self.username = username
            changed = True
        if not self.aliases or self.aliases[-1] != display_name:
            if display_name in self.aliases:
                self.aliases.remove(display_name)
            self.aliases.append(display_name)
            changed = True
        if changed:
            self.save()

    def load(self) -> None:
        """Loads this user's profile and memory from disk, if they exist."""
        if self.profile_path.exists():
            profile = json.loads(self.profile_path.read_text(encoding="utf-8"))
            self.username = profile.get("username")
            self.aliases = profile.get("aliases", [])
        if self.memory_path.exists():
            self.user_memory = self.memory_path.read_text(encoding="utf-8")
        if self.private_memory_path.exists():
            self.private_memory = self.private_memory_path.read_text(encoding="utf-8")

    def save(self) -> None:
        """Writes this user's profile and memory to disk."""
        write_atomic(
            self.profile_path,
            json.dumps({"user": self.user, "username": self.username, "aliases": self.aliases}, indent=2),
        )
        write_atomic(self.memory_path, self.user_memory)
        write_atomic(self.private_memory_path, self.private_memory)
