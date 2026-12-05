import asyncio

from discordpybot.memory.conversation import Conversation
from discordpybot.memory.user import User


class MemoryManager:
    """
    Loads and caches people (User) and channels (Conversation). There is only
    ever one object per ID, so every part of the bot sees the same data.
    """

    def __init__(self) -> None:
        # People loaded so far, keyed by Discord user ID
        self.users: dict[str, User] = {}
        # Channels and DMs loaded so far, keyed by Discord channel ID
        self.conversations: dict[str, Conversation] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def get_user(self, user: str) -> User:
        """
        Returns the User for this ID, loading them from disk the first time.
        A user with no saved files is created and their files are written.
        """
        if user not in self.users:
            new_user = User(user)
            if new_user.folder.exists():
                new_user.load()
            else:
                new_user.save()  # first time we've seen them: create their files
            self.users[user] = new_user
        return self.users[user]

    def get_conversation(self, channel_id: str, is_dm: bool) -> Conversation:
        """Returns the Conversation for this channel or DM, loading it from disk the first time."""
        if channel_id not in self.conversations:
            convo = Conversation(channel_id, is_dm)
            convo.load()
            self.conversations[channel_id] = convo
        return self.conversations[channel_id]

    def channel_lock(self, channel_id: str) -> asyncio.Lock:
        """
        Hold while handling a message in this channel, so replies happen in
        order and each one sees the messages before it.
        """
        return self._lock(f"channel:{channel_id}")

    def memory_lock(self, user: str) -> asyncio.Lock:
        """
        Hold while updating this user's memory. Their memory can be updated
        from several channels at once; without this, one update could
        overwrite another's.
        """
        return self._lock(f"memory:{user}")

    def _lock(self, key: str) -> asyncio.Lock:
        if key not in self._locks:
            self._locks[key] = asyncio.Lock()
        return self._locks[key]
