"""
Starts the bot. Run from the project folder with:  python .

This is the only file that knows about every part. It builds each one and
connects them; the parts themselves never create each other.
"""

import asyncio

import discord

import config
from bot import Bot
from db.store import create_db_engine, Store
from services.file_service import FileService
from services.llm_service import LLMService
from services.memory_service import MemoryService
from services.mcp_service import MCPService
from services.message_service import MessageService


async def run() -> None:
    # Start the MCP server as a subprocess. It stays up while the bot
    # runs and is shut down when this block exits (including on Ctrl+C).
    async with MCPService("mcp_server", cwd=config.PROJECT_DIR) as tools:
        print(f"MCP tools: {', '.join(t.name for t in tools.tools)}")
        await run_bot(tools)


async def run_bot(tools: MCPService) -> None:
    engine = create_db_engine(config.DATABASE_PATH)
    try:
        store = Store(engine)
        files = FileService(config.USER_DATA_DIR, config.CHANNEL_DATA_DIR)
        chat_llm = LLMService(
            model=config.CHAT_MODEL,
            think=config.THINK,
            max_tool_calls=config.MAX_TOOL_CALLS,
            # TEMPERATURE, plus anything extra in LLM_OPTIONS (which wins if both set it)
            options={"temperature": config.TEMPERATURE, **config.LLM_OPTIONS},
            # Only the chat model gets tools: the memory model just summarizes
            tools=tools,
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
            store,
            chat_llm,
            chat_prompt=(config.PROMPT_DIR / "general_chat.md").read_text(encoding="utf-8"),
            memory=memory,
            max_history=config.MAX_MESSAGE_LENGTH,
            compact_count=config.COMPACT_MESSAGE_LENGTH,
        )
        bot = Bot(
            handler=service.handle,
            channel_ids=config.CHANNEL_IDS,
            max_message_length=config.DISCORD_MAX_SEND_LENGTH
        )
        # "async with" closes the Discord connection cleanly when the bot stops
        async with bot:
            await bot.start(config.DISCORD_TOKEN)
    finally:
        engine.dispose()


def main() -> None:
    # bot.run() used to set up logging and the event loop; with the MCP server
    # to start first, both are done here instead
    discord.utils.setup_logging()
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass    # Ctrl+C: everything has already been shut down by the async withs


if __name__ == "__main__":
    main()
