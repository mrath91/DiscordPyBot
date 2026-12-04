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
USERS_DIR = DATA_DIR / "users"
