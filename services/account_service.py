"""
The play-money trading game: its rules, and the per-reply tools that enforce
them.

MessageService uses two methods: tools_for (the account tools for one reply)
and prompt_values (the rules as the chat prompt states them). Keeping both
here means the rules the tools enforce and the rules the model is told can't
drift apart.

The trading itself (positions, margin checks, the account report) lives in
tools/account_tools.py, built fresh for each reply.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, tzinfo, UTC

from db.store import Store
from tools.account_tools import AccountTools
from tools.stock_tools import get_share_price_cents


log = logging.getLogger(__name__)


class AccountService:
    """The trading game's rules, and the account tools built from them."""

    def __init__(
        self, store: Store, starting_cash_cents: int, short_margin: float, market_timezone: tzinfo,
    ) -> None:
        # Checked here, at startup, rather than on the first trade: the tools'
        # "most you can short" works out to a division by (short_margin - 1)
        if short_margin <= 1:
            raise ValueError(f"short_margin ({short_margin}) must be over 1")
        self.store = store
        self.starting_cash_cents = starting_cash_cents  # what a new account starts with
        # Cash needed before buying or shorting, as a multiple of all short positions' value
        self.short_margin = short_margin
        # The stock market's own timezone: whether it's a trading day is
        # decided there, not wherever the bot happens to run
        self.market_timezone = market_timezone

    def tools_for(self, user_id: int) -> AccountTools:
        """The account tools for one reply, bound to this person's account."""
        return AccountTools(
            self.store, user_id,
            starting_cash_cents=self.starting_cash_cents, short_margin=self.short_margin,
            market_timezone=self.market_timezone,
        )

    def prompt_values(self) -> dict[str, str]:
        """
        The rules as the chat prompt states them, for its {starting_cash} and
        {short_margin} placeholders: e.g. "$100,000" and "150%".
        """
        return {
            "starting_cash": f"${self.starting_cash_cents / 100:,.0f}",
            "short_margin": f"{self.short_margin:.0%}",
        }

    async def scheduled_reports(self) -> list[tuple[int, list[str]]]:
        """
        Every account's Discord-ready report, for the bot's scheduled posts,
        each starting with a heading that names whose it is. The name comes
        from the database (saved with each message), so it doesn't depend on
        what Discord happens to have cached.
        """
        if self._is_weekend():
            log.info("Weekend: no scheduled reports to generate")
            return []
        user_ids = self.store.account_user_ids()
        # All accounts at once: each summary fetches its prices in threads,
        # so running them together is much faster than one after another
        results = await asyncio.gather(
            *(self._report_for(user_id) for user_id in user_ids),
            return_exceptions=True,
        )
        reports = []
        for user_id, result in zip(user_ids, results):
            if isinstance(result, BaseException):
                log.error("Couldn't build the report for user %s", user_id, exc_info=result)
            elif result:
                reports.append((user_id, [f"**{self._name_of(user_id)}'s account report**", *result]))
        return reports

    def _name_of(self, user_id: int) -> str:
        """The user's display name as last saved, or their ID if they were never saved."""
        user = self.store.get_user(user_id)
        return user.display_name if user is not None else f"User {user_id}"

    async def _report_for(self, user_id: int) -> list[str]:
        tools = self.tools_for(user_id)
        await tools.account_summary()   # the text it returns is for the model; ignored here
        return tools.reports

    async def record_daily_close(self) -> None:
        """
        Saves today's closing price for every ticker to price_history. Run by
        the bot once a day after the market closes. Skips weekends, when there's
        no new close (yfinance would return Friday's again). Market holidays
        aren't detected: on one, the previous trading day's close is saved again.
        """
        if self._is_weekend():
            log.info("Weekend: no closing prices to record")
            return
        timestamp = datetime.now(UTC)
        tickers = self.store.get_all_tickers()

        # Step 1: one gather, every fetch at once. Each to_thread(...) is one
        # awaitable; the * spreads them out as separate arguments.
        prices = await asyncio.gather(
            *(asyncio.to_thread(get_share_price_cents, t.ticker) for t in tickers)
        )

        # Step 2: gather returns results in the same order as its arguments,
        # so zip pairs each ticker with its own price
        for ticker, price in zip(tickers, prices):
            if price is None:
                log.warning("No closing price for %s; skipped", ticker.ticker)
                continue
            self.store.add_price_history(ticker.ticker_id, price, timestamp)
        log.info("Recorded closing prices for %d ticker(s)", sum(p is not None for p in prices))

    def _is_weekend(self) -> bool:
        return datetime.now(self.market_timezone).weekday() >= 5
