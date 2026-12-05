"""Settings shared across the bot, read from the environment and .env."""
import os
from pathlib import Path

from dotenv import load_dotenv

# src/discordpybot/config.py -> project root is two folders above the package
PROJECT_ROOT = Path(__file__).resolve().parents[2]

load_dotenv(PROJECT_ROOT / ".env")

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")

# Where users' chat history and memory are stored. Kept outside the code and
# gitignored. Set DATA_DIR in .env to store it somewhere else.
DATA_DIR = Path(os.getenv("DATA_DIR", PROJECT_ROOT / "data"))
USERS_DIR = DATA_DIR / "users"        # per person: profile, memory.md, private.md
CHANNELS_DIR = DATA_DIR / "channels"  # per channel or DM: recent conversation

# Once a channel's history grows past MAX messages, the memory agent folds the
# oldest into the participants' memory and removes them, keeping the most recent KEEP.
MAX_CHAT_HISTORY_LENGTH = int(os.getenv("MAX_CHAT_HISTORY_LENGTH", "40"))
KEEP_RECENT_MESSAGES = int(os.getenv("KEEP_RECENT_MESSAGES", "20"))

# Ollama model for each agent. Override in .env to try other models.
CHAT_MODEL = os.getenv("CHAT_MODEL", "qwen3.8")
MEMORY_MODEL = os.getenv("MEMORY_MODEL", "qwen3.8")

# Server channels the bot responds in. In .env, a comma-separated list of IDs
# with no brackets or quotes, e.g. CHANNEL_IDS=1324845657424396440,987654321
CHANNEL_IDS = {i.strip() for i in os.getenv("CHANNEL_IDS", "").split(",") if i.strip()}