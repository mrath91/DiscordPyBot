"""
Starts the bot. Run from the project folder with:  python .

This is the only file that knows about every part. It builds each one and
connects them; the parts themselves never create each other.
"""

import asyncio
import logging

import discord

import config
from bot import Bot
from db.store import create_db_engine, Store
from services.account_service import AccountService
from services.llm_service import LLMService
from services.memory_service import MemoryService
from services.message_service import MessageService
from tools.account_tools import TOOL_NAMES as ACCOUNT_TOOL_NAMES
from tools.chat_tools import TOOL_NAMES as CHAT_TOOL_NAMES
from tools.combined_tools import CombinedTools
from tools.memory_tools import TOOL_NAMES as MEMORY_TOOL_NAMES
from tools.nfl_tools import NFLTools
from tools.stock_tools import TOOL_NAMES as STOCK_TOOL_NAMES
from tools.time_tools import TimeTools
from tools.web_tools import WebSearchTools
from utils.prompts import load_prompt
from utils.skills import load_skills

log = logging.getLogger(__name__)

async def run() -> None:
    # Tools with no user involved: one set, shared by every reply
    tools = CombinedTools(
        TimeTools(),
        NFLTools(),
        WebSearchTools(max_results=config.WEB_SEARCH_RESULTS, page_chars=config.WEB_PAGE_CHARS),
    )
    log.info("Tools: %s", ", ".join(t["function"]["name"] for t in tools.ollama_tools()))
    # Added to each reply, bound to the person answered
    log.info("Stock tools (per reply): %s", ", ".join(STOCK_TOOL_NAMES))
    log.info("Chat search tools (per reply): %s", ", ".join(CHAT_TOOL_NAMES))
    log.info("Memory tools (per reply): %s", ", ".join(MEMORY_TOOL_NAMES))
    log.info("Account tools (per reply): %s", ", ".join(ACCOUNT_TOOL_NAMES))
    skills = load_skills(config.SKILL_DIR)
    log.info("Skills: %s", ", ".join(skill.name for skill in skills) or "none")

    engine = create_db_engine(config.DATABASE_PATH)
    try:
        store = Store(engine)
        chat_llm = LLMService(
            model=config.CHAT_MODEL,
            backend=config.LLM_BACKEND,
            base_url=config.LLM_BASE_URL,
            api_key=config.LLM_API_KEY,
            think=config.THINK,
            max_tool_calls=config.MAX_TOOL_CALLS,
            # TEMPERATURE, plus anything extra in LLM_OPTIONS (which wins if both set it)
            options={"temperature": config.TEMPERATURE, **config.LLM_OPTIONS},
            tools=tools,
        )
        # Extracts facts and rewrites memory summaries: same model, no tools, low temperature
        memory_llm = LLMService(
            model=config.CHAT_MODEL,
            backend=config.LLM_BACKEND,
            base_url=config.LLM_BASE_URL,
            api_key=config.LLM_API_KEY,
            think=config.THINK,
            options={"temperature": config.MEMORY_TEMPERATURE, **config.LLM_OPTIONS},
        )
        memory = MemoryService(
            store,
            memory_llm,
            memory_prompt=load_prompt(config.PROMPT_DIR, "memory_consolidation.md"),
            extraction_prompt=load_prompt(config.PROMPT_DIR, "memory_extraction.md"),
            fact_style=load_prompt(config.PROMPT_DIR, "shared/fact_style.md"),
            rewrite_after=config.MEMORY_REWRITE_AFTER,
            memory_max_chars=config.MEMORY_MAX_CHARS,
            extract_after=config.MEMORY_EXTRACT_AFTER,
            extract_batch=config.MEMORY_EXTRACT_BATCH,
            max_fact_length=config.MEMORY_MAX_FACT_CHARS,
        )
        accounts = AccountService(
            store,
            starting_cash_cents=config.ACCOUNT_STARTING_CASH_CENTS,
            short_margin=config.ACCOUNT_SHORT_MARGIN,
            market_timezone=config.MARKET_TIMEZONE,
        )
        service = MessageService(
            store,
            chat_llm,
            memory,
            accounts,
            chat_prompt=load_prompt(config.PROMPT_DIR, "general_chat.md"),
            max_history=config.MAX_MESSAGE_HISTORY,
            timezone=config.REPORT_TIMEZONE,
            skills=skills,
            chat_search_results=config.CHAT_SEARCH_RESULTS,
        )
        bot = Bot(
            handler=service.handle,
            channel_ids=config.CHANNEL_IDS,
            max_message_length=config.DISCORD_MAX_SEND_LENGTH,
            report_source=accounts.scheduled_reports,
            report_channel_id=config.REPORT_CHANNEL_ID,
            report_times=config.REPORT_SCHEDULE_TIMES,
            close_recorder=accounts.record_daily_close,
            close_time=config.RECORD_CLOSE_TIME,
        )
        # "async with" closes the Discord connection cleanly when the bot stops
        async with bot:
            await bot.start(config.DISCORD_TOKEN)
    finally:
        engine.dispose()


def main() -> None:
    # Logging and the event loop are set up here rather than by bot.run(),
    # so run() can close the database when the bot stops
    discord.utils.setup_logging()
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass    # Ctrl+C: the bot and database were already closed in run()


if __name__ == "__main__":
    main()
