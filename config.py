"""Settings, read once from the environment (and from .env, if present)."""
import os

from dotenv import load_dotenv

# Copies the values in .env into the environment. Values already set in the
# real environment win, so a deployed bot can be configured without a .env file.
load_dotenv()

# The bot's login token. os.environ[...] fails right away if it's missing,
# rather than with a confusing login error later.
DISCORD_TOKEN: str = os.environ["DISCORD_TOKEN"]

# Channels where the bot replies to every message, not only when mentioned.
# In .env this is a comma-separated list, e.g. CHANNEL_IDS=123,456
# Empty entries and stray spaces are ignored, so an empty value gives an empty set.
CHANNEL_IDS: set[str] = {
    channel_id.strip()
    for channel_id in os.environ.get("CHANNEL_IDS", "").split(",")
    if channel_id.strip()
}
