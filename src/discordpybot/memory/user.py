import json
from pathlib import Path

from discordpybot import config


# Once history grows past MAX, the memory agent folds the oldest messages into
# the user's memory.md and removes them, keeping the most recent KEEP.
MAX_CHAT_HISTORY_LENGTH = 40
KEEP_RECENT_MESSAGES = 20


class User:
    def __init__(
        self,
        user: str,
        username: str | None = None,
        aliases: list[str] | None = None,
        chat_history: list[dict] | None = None,
        user_memory: str = "",
    ) -> None:

        self.user = user
        # Current Discord username (unique handle)
        self.username = username
        # Every display name / server nickname seen for this user, oldest first
        self.aliases = aliases if aliases is not None else []
        # Messages in Ollama's format: {"role": "user" | "assistant", "content": "..."}
        self.chat_history = chat_history if chat_history is not None else []
        self.user_memory = user_memory

    @property
    def folder(self) -> Path:
        """Folder holding this user's files: data/users/<user>/"""
        return config.USERS_DIR / self.user

    @property
    def memory_path(self) -> Path:
        return self.folder / "memory.md"

    @property
    def history_path(self) -> Path:
        return self.folder / "history.json"

    @property
    def profile_path(self) -> Path:
        """Who this user is: ID, current username and display-name aliases."""
        return self.folder / "profile.json"

    def update_identity(self, username: str, display_name: str) -> None:
        """
        Records the user's current username, and adds their display name to
        their aliases if it's one we haven't seen. Saves only if something changed.
        """
        changed = False
        if username != self.username:
            self.username = username
            changed = True
        if display_name not in self.aliases:
            self.aliases.append(display_name)
            changed = True
        if changed:
            self.save()

    def load(self) -> None:
        """Loads this user's profile, memory and chat history from disk, if they exist."""
        if self.profile_path.exists():
            profile = json.loads(self.profile_path.read_text(encoding="utf-8"))
            self.username = profile.get("username")
            self.aliases = profile.get("aliases", [])
        if self.memory_path.exists():
            self.user_memory = self.memory_path.read_text(encoding="utf-8")
        if self.history_path.exists():
            data = json.loads(self.history_path.read_text(encoding="utf-8"))
            self.chat_history = data.get("chat_history", [])

    def save(self) -> None:
        """Writes this user's profile, memory and chat history to disk."""
        self.folder.mkdir(parents=True, exist_ok=True)
        self.profile_path.write_text(
            json.dumps(
                {"user": self.user, "username": self.username, "aliases": self.aliases},
                indent=2,
            ),
            encoding="utf-8",
        )
        self.memory_path.write_text(self.user_memory, encoding="utf-8")
        self.history_path.write_text(
            json.dumps({"chat_history": self.chat_history}, indent=2),
            encoding="utf-8",
        )

    @property
    def display_name(self) -> str:
        """The most recent display name seen, falling back to username or ID."""
        return self.aliases[-1] if self.aliases else (self.username or self.user)

    @property
    def needs_compaction(self) -> bool:
        """True when history is long enough for the memory agent to summarize."""
        return len(self.chat_history) > MAX_CHAT_HISTORY_LENGTH

    def add_chat(self, messages: list[dict]) -> None:
        """
        Appends messages to the chat history and saves. History is not trimmed
        here: the memory agent summarizes old messages into memory.md first,
        then removes them, so nothing is lost.
        """
        self.chat_history.extend(messages)
        self.save()


# if __name__ == "__main__":
#     user = User("test_user")
#     user.user_memory = "This is a test memory."
#     user.chat_history = [
#         {"role": "user", "content": "Hello!"},
#         {"role": "assistant", "content": "Hi! How are you?"},
#     ]
#     user.save()
#     user2 = User("test_user2")
#     user2.user_memory = "This is another test memory."
#     user2.chat_history = [
#         {"role": "user", "content": "Hi there!"},
#         {"role": "assistant", "content": "Hey! What's up?"},
#     ]
#     user2.save()
