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
# REPORT_CHANNEL_ID (set in .env) at each of REPORT_SCHEDULE_TIMES.
# Without a channel, no reports are posted.
REPORT_CHANNEL_ID: str | None = os.environ.get("REPORT_CHANNEL_ID") or None
# The timezone the times below are in (an IANA name, e.g. "America/New_York")
REPORT_TIMEZONE: ZoneInfo = ZoneInfo("America/Los_Angeles")
# When to post, as times of day: add or remove entries to change the schedule
REPORT_SCHEDULE_TIMES: list[time] = [
    time(hour=8, minute=5, tzinfo=REPORT_TIMEZONE),
    time(hour=20, minute=5, tzinfo=REPORT_TIMEZONE),
]

# When each ticker's closing price is saved to price_history, on weekdays.
# In market time, so it can't drift if REPORT_TIMEZONE changes. US markets
# close at 16:00 Eastern; waiting a while after that lets the final price settle.
MARKET_TIMEZONE: ZoneInfo = ZoneInfo("America/New_York")
RECORD_CLOSE_TIME: time = time(hour=17, minute=30, tzinfo=MARKET_TIMEZONE)

# Where the database lives, relative to the project folder. The default,
# data/, is in .gitignore: people's chats and memory must never be committed.
DATA_DIR: Path = PROJECT_DIR / os.environ.get("DATA_DIR", "data")


# Context budget: how much goes into the chat model's context. Lower these if
# the model server says a request exceeds its context size.
# How many of a channel's most recent messages the chat model sees
MAX_MESSAGE_HISTORY: int = 16
# Results per web search. Fixed here, not chosen by the model: each result
# means a page fetch, and its text goes into the context.
WEB_SEARCH_RESULTS: int = 6
# Longest page text visit_page returns, in characters
WEB_PAGE_CHARS: int = 4000
# Most messages one search of the chat history returns
CHAT_SEARCH_RESULTS: int = 6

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
# Which server runs the model: "ollama", or "openai" for an OpenAI-compatible
# server (llama.cpp's llama-server, started with --jinja so tools work).
LLM_BACKEND: str = os.environ.get("LLM_BACKEND", "ollama")
# The server's address. Empty means the backend's default: Ollama on this
# machine. For llama-server, e.g. http://localhost:8080/v1
LLM_BASE_URL: str | None = os.environ.get("LLM_BASE_URL") or (
    "http://localhost:8080/v1" if LLM_BACKEND == "openai" else None
)
# Only checked if llama-server was started with --api-key
LLM_API_KEY: str | None = os.environ.get("LLM_API_KEY") or None
# llama-server runs the one model it was started with and ignores this name
CHAT_MODEL = "gpt-oss:20b"
THINK = False
TEMPERATURE = 1.0
LLM_OPTIONS: dict = {}
MAX_TOOL_CALLS: int = 8

# The models' instructions, one markdown file each
PROMPT_DIR: Path = PROJECT_DIR / "prompts"
# Extra instructions the chat model only gets when a message needs them
SKILL_DIR: Path = PROJECT_DIR / "skills"

DATABASE_PATH: Path = DATA_DIR / "bot.db"
