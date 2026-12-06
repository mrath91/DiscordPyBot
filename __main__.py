"""
Starts the bot. Run from the project folder with:  python .

This is the only file that knows about every part. It builds each one and
connects them; the parts themselves never create each other.
"""

import config
from bot import Bot
from services.file_service import FileService
from services.llm_service import LLMService
from services.memory_service import MemoryService
from services.message_service import MessageService


def main() -> None:
    files = FileService(config.USER_DATA_DIR, config.CHANNEL_DATA_DIR)
    chat_llm = LLMService(
        model=config.CHAT_MODEL,
        think=config.THINK,
        # TEMPERATURE, plus anything extra in LLM_OPTIONS (which wins if both set it)
        options={"temperature": config.TEMPERATURE, **config.LLM_OPTIONS},
    )
    memory_llm = LLMService(
        model=config.COMPACTION_MODEL,
        think=config.THINK,
        options={"temperature": config.COMPACTION_TEMPERATURE},
    )
    # read_text fails right away if the prompt file is missing,
    # rather than the bot running with no instructions
    memory = MemoryService(
        memory_llm,
        memory_prompt=(config.PROMPT_DIR / "memory_management.md").read_text(encoding="utf-8"),
    )
    service = MessageService(
        files,
        chat_llm,
        chat_prompt=(config.PROMPT_DIR / "general_chat.md").read_text(encoding="utf-8"),
        memory=memory,
        max_history=config.MAX_MESSAGE_LENGTH,
        compact_count=config.COMPACT_MESSAGE_LENGTH,
    )
    bot = Bot(handler=service.handle, channel_ids=config.CHANNEL_IDS)
    # run() starts the event loop, sets up logging, and stops cleanly on Ctrl+C
    bot.run(config.DISCORD_TOKEN)


if __name__ == "__main__":
    main()
