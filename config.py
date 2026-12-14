"""Settings, read once from the environment (and from .env, if present)."""
import os
from pathlib import Path
from datetime import time
from zoneinfo import ZoneInfo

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

# Scheduled account reports: every account's report is posted to
# REPORT_CHANNEL_ID at each of REPORT_SCHEDULE_TIMES, in REPORT_TIMEZONE.
# Without a channel, no reports are posted. In .env, e.g.:
#   REPORT_CHANNEL_ID=123456789012345678
#   REPORT_TIMES=08:00,20:00               # 24-hour clock, comma-separated
#   REPORT_TIMEZONE=America/New_York       # an IANA timezone name
REPORT_CHANNEL_ID: str | None = os.environ.get("REPORT_CHANNEL_ID") or None
REPORT_TIMEZONE: ZoneInfo = ZoneInfo(os.environ.get("REPORT_TIMEZONE", "America/Los_Angeles"))


def _parse_times(text: str, timezone: ZoneInfo) -> list[time]:
    """ "08:00, 20:30" -> those times of day in timezone. Fails at startup on a typo."""
    times = []
    for part in text.split(","):
        if not part.strip():
            continue
        try:
            hour, minute = (int(n) for n in part.strip().split(":"))
            times.append(time(hour=hour, minute=minute, tzinfo=timezone))
        except ValueError:
            raise ValueError(f"REPORT_TIMES: '{part.strip()}' isn't a time like 08:00 or 20:30") from None
    return times


REPORT_SCHEDULE_TIMES: list[time] = _parse_times(os.environ.get("REPORT_TIMES", "22:00"), REPORT_TIMEZONE)

# Where the database lives, relative to the project folder. The default,
# data/, is in .gitignore: people's chats and memory must never be committed.
DATA_DIR: Path = PROJECT_DIR / os.environ.get("DATA_DIR", "data")


# How many of a channel's most recent messages the chat model sees
MAX_MESSAGE_HISTORY: int = 20

# Memory: each person has a markdown summary (public and private). The chat
# model appends new facts to it; once MEMORY_REWRITE_AFTER facts have been
# added, it's rewritten in the background with them merged in, kept under
# MEMORY_MAX_CHARS characters (about 4 characters a token).
MEMORY_REWRITE_AFTER: int = 5
MEMORY_MAX_CHARS: int = 2000
# The rewrite should stick to the facts, not get creative
MEMORY_TEMPERATURE: float = 0.2

# Memory extraction: besides the facts the chat model saves while replying,
# a background job reads each channel's saved messages for facts about every
# person in them. It runs once a channel has MEMORY_EXTRACT_AFTER messages
# from people that haven't been read yet, and reads at most
# MEMORY_EXTRACT_BATCH messages (the bot's included) at a time.
MEMORY_EXTRACT_AFTER: int = 10
MEMORY_EXTRACT_BATCH: int = 40
# Longest single fact the remember tool or extraction may save: one fact, not a summary
MEMORY_MAX_FACT_CHARS: int = 300

# Trading accounts (play money). Amounts are in cents.
# What a new account starts with: $100,000
ACCOUNT_STARTING_CASH_CENTS: int = 10_000_000
# Buying or shorting needs cash of at least this many times the current value
# of all short positions (Reg T initial margin: the short sale's proceeds plus
# 50%). That caps shorts at about twice the account's equity. Must be over 1.
ACCOUNT_SHORT_MARGIN: float = 1.5

# LLM configuration
CHAT_MODEL = "gpt-oss:20b"
THINK = "low"
TEMPERATURE = 0.7
LLM_OPTIONS: dict = {}
MAX_TOOL_CALLS: int = 8

# The models' instructions, one markdown file each
PROMPT_DIR: Path = PROJECT_DIR / "prompts"

DATABASE_PATH: Path = DATA_DIR / "bot.db"
