from discordpybot.memory.user import User


class MemoryManager:
    def __init__(self) -> None:
        # Users loaded so far, keyed by their ID (e.g. str(message.author.id))
        self.users: dict[str, User] = {}

    def get_user(self, user: str) -> User:
        """
        Returns the User for this ID, loading them from disk the first time.
        A user with no saved files is created, with empty memory and
        history, and their files are written to disk.
        """
        if user not in self.users:
            new_user = User(user)
            if new_user.folder.exists():
                new_user.load()
            else:
                new_user.save()  # first time we've seen them: create their files
            self.users[user] = new_user
        return self.users[user]


if __name__ == "__main__":
    memory = MemoryManager()
    for name in ["test_user", "test_user2"]:
        u = memory.get_user(name)
        print(u.user, "|", u.user_memory, "|", u.chat_history)
