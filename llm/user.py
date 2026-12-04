import json
from pathlib import Path

MEMORY_DIR = Path(__file__).parent / "memory"


class User:
    def __init__(self, user: str, chat_history: list[dict] | None = None, user_memory: str = "") -> None:
        self.user = user
        # Messages in Ollama's format: {"role": "user" | "assistant", "content": "..."}
        self.chat_history = chat_history if chat_history is not None else []
        self.user_memory = user_memory

    @property
    def folder(self) -> Path:
        """Folder holding this user's files: memory/<user>/"""
        return MEMORY_DIR / self.user

    @property
    def memory_path(self) -> Path:
        return self.folder / f"{self.user}.md"

    @property
    def history_path(self) -> Path:
        return self.folder / f"{self.user}.json"

    def load(self) -> None:
        """Loads this user's memory and chat history from disk, if they exist."""
        if self.memory_path.exists():
            self.user_memory = self.memory_path.read_text(encoding="utf-8")
        if self.history_path.exists():
            data = json.loads(self.history_path.read_text(encoding="utf-8"))
            self.chat_history = data.get("chat_history", [])

    def save(self) -> None:
        """Writes this user's memory and chat history to disk."""
        self.folder.mkdir(parents=True, exist_ok=True)
        self.memory_path.write_text(self.user_memory, encoding="utf-8")
        self.history_path.write_text(
            json.dumps({"chat_history": self.chat_history}, indent=2),
            encoding="utf-8",
        )

    def add_chat(self, messages: list[dict]) -> None:
        """Appends messages to the chat history and saves."""
        self.chat_history.extend(messages)
        self.save()


if __name__ == "__main__":
    user = User("test_user")
    user.user_memory = "This is a test memory."
    user.chat_history = [
        {"role": "user", "content": "Hello!"},
        {"role": "assistant", "content": "Hi! How are you?"},
    ]
    user.save()
    user2 = User("test_user2")
    user2.user_memory = "This is another test memory."
    user2.chat_history = [
        {"role": "user", "content": "Hi there!"},
        {"role": "assistant", "content": "Hey! What's up?"},
    ]
    user2.save()
