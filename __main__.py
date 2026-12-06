"""
Starts the bot. Run from the project folder with:  python .

This is the only file that knows about every part. It builds each one and
connects them; the parts themselves never create each other.
"""

import config
from bot import Bot
from services.file_service import FileService
from services.llm_service import LLMService
from services.message_service import MessageService


def main() -> None:
    files = FileService(config.USER_DATA_DIR, config.CHANNEL_DATA_DIR)
    chat_llm = LLMService(
        model=config.CHAT_MODEL,
        think=config.THINK,
        # TEMPERATURE, plus anything extra in LLM_OPTIONS (which wins if both set it)
        options={"temperature": config.TEMPERATURE, **config.LLM_OPTIONS},
    )
    service = MessageService(
        files,
        chat_llm,
        max_history=config.MAX_MESSAGE_HISTORY,
        compact_count=config.COMPACT_MESSAGE_HISTORY,
    )
    bot = Bot(handler=service.handle, channel_ids=config.CHANNEL_IDS)
    # run() starts the event loop, sets up logging, and stops cleanly on Ctrl+C
    bot.run(config.DISCORD_TOKEN)


if __name__ == "__main__":
    main()
