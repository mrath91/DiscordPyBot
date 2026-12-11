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
from services.llm_service import LLMService
from services.mcp_service import MCPService
from services.memory_tools import TOOL_NAMES as MEMORY_TOOL_NAMES
from services.message_service import MessageService


async def run() -> None:
    # Start the MCP server as a subprocess. It stays up while the bot
    # runs and is shut down when this block exits (including on Ctrl+C).
    async with MCPService("mcp_server", cwd=config.PROJECT_DIR) as tools:
        print(f"MCP tools: {', '.join(t.name for t in tools.tools)}")
        # Not from the MCP server: added to each reply, bound to the person answered
        print(f"Memory tools (per reply): {', '.join(MEMORY_TOOL_NAMES)}")
        await run_bot(tools)


async def run_bot(tools: MCPService) -> None:
    engine = create_db_engine(config.DATABASE_PATH)
    try:
        store = Store(engine)
        chat_llm = LLMService(
            model=config.CHAT_MODEL,
            think=config.THINK,
            max_tool_calls=config.MAX_TOOL_CALLS,
            # TEMPERATURE, plus anything extra in LLM_OPTIONS (which wins if both set it)
            options={"temperature": config.TEMPERATURE, **config.LLM_OPTIONS},
            tools=tools,
        )
        # Extracts facts and rewrites memory summaries: same model, no tools, low temperature
        memory_llm = LLMService(
            model=config.CHAT_MODEL,
            think=config.THINK,
            options={"temperature": config.MEMORY_TEMPERATURE, **config.LLM_OPTIONS},
        )
        service = MessageService(
            store,
            chat_llm,
            memory_llm,
            chat_prompt=(config.PROMPT_DIR / "general_chat.md").read_text(encoding="utf-8"),
            memory_prompt=(config.PROMPT_DIR / "memory_consolidation.md").read_text(encoding="utf-8"),
            extraction_prompt=(config.PROMPT_DIR / "memory_extraction.md").read_text(encoding="utf-8"),
            max_history=config.MAX_MESSAGE_HISTORY,
            rewrite_after=config.MEMORY_REWRITE_AFTER,
            memory_max_chars=config.MEMORY_MAX_CHARS,
            extract_after=config.MEMORY_EXTRACT_AFTER,
            extract_batch=config.MEMORY_EXTRACT_BATCH,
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
