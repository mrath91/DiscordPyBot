"""
Starts the bot. Run from the project folder with:  python .

This is the only file that knows about every part. It builds each one and
connects them; the parts themselves never create each other.
"""
import config
from bot import Bot
from services.message_service import MessageService


def main() -> None:
    service = MessageService()
    bot = Bot(handler=service.handle, channel_ids=config.CHANNEL_IDS)
    # run() starts the event loop, sets up logging, and stops cleanly on Ctrl+C
    bot.run(config.DISCORD_TOKEN)


if __name__ == "__main__":
    main()
