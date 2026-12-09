"""Settings, read once from the environment (and from .env, if present)."""
import os
from pathlib import Path

from dotenv import load_dotenv

# The folder this file is in. Paths below are taken from here, not from
# wherever the bot was started, so it always finds the same files.
PROJECT_DIR: Path = Path(__file__).resolve().parent

# Copies the values in .env into the environment. Values already set in the
# real environment win, so a deployed bot can be configured without a .env file.
load_dotenv(PROJECT_DIR / ".env")

# The bot's login token. os.environ[...] fails right away if it's missing,
# rather than with a confusing login error later.
DISCORD_TOKEN: str = os.environ["DISCORD_TOKEN"]

# Discord has a max send length of 2000 characters per message
DISCORD_MAX_SEND_LENGTH: int = 2000

# Channels where the bot replies to every message, not only when mentioned.
# In .env this is a comma-separated list, e.g. CHANNEL_IDS=123,456
# Empty entries and stray spaces are ignored, so an empty value gives an empty set.
CHANNEL_IDS: set[str] = {
    channel_id.strip()
    for channel_id in os.environ.get("CHANNEL_IDS", "").split(",")
    if channel_id.strip()
}

# Where the database lives, relative to the project folder. The default,
# data/, is in .gitignore: people's chats and memory must never be committed.
DATA_DIR: Path = PROJECT_DIR / os.environ.get("DATA_DIR", "data")


# How many of a channel's most recent messages the chat model sees
MAX_MESSAGE_HISTORY: int = 20

# LLM configuration
CHAT_MODEL = "gpt-oss:20b"
THINK = "low"
TEMPERATURE = 0.7
LLM_OPTIONS: dict = {}
MAX_TOOL_CALLS: int = 8

# The models' instructions, one markdown file each
PROMPT_DIR: Path = PROJECT_DIR / "prompts"

DATABASE_PATH: Path = DATA_DIR / "bot.db"
