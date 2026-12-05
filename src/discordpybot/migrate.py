"""
One-time migration from per-user chat history to per-channel history.

Before, each user had data/users/<id>/history.json. Those messages don't say
which channel they came from, so they can't be moved into data/channels/.
Instead, this folds each old history into that user's memory.md with the
memory agent, then renames the file to history.legacy.json (kept, not deleted).

Run once, with Ollama running:  python -m discordpybot.migrate
"""
import asyncio
import json

from discordpybot import config
from discordpybot.agents import MemoryAgent
from discordpybot.memory import MemoryManager, format_transcript


async def migrate() -> None:
    manager = MemoryManager()
    agent = MemoryAgent()
    if not config.USERS_DIR.exists():
        print("No users to migrate.")
        return

    for folder in sorted(config.USERS_DIR.iterdir()):
        legacy = folder / "history.json"
        if not legacy.exists():
            continue
        user = manager.get_user(folder.name)
        messages = json.loads(legacy.read_text(encoding="utf-8")).get("chat_history", [])

        if messages:
            # Old messages have no author info: they were all this user and the bot
            transcript = format_transcript([
                {**m, "name": user.display_name, "author_id": user.user} if m["role"] == "user" else m
                for m in messages if m.get("role") in ("user", "assistant")
            ], focus_id=user.user)
            # These came from DMs and channels mixed together. memory.md was
            # already built from them and used everywhere, so they go there.
            await agent.update_memory(user, transcript, private=False, manager=manager)

        legacy.rename(folder / "history.legacy.json")
        print(f"{user.display_name} ({user.user}): folded {len(messages)} messages into memory.md")


if __name__ == "__main__":
    asyncio.run(migrate())
