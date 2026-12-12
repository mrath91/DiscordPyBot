"""
The tool the chat model calls to remember things about the person it's talking to.

Built fresh for every reply, bound to that reply's user and to public or
private memory. The model only ever supplies the fact, never whose memory it
is, so it can't write to anyone else's.

The model only adds facts. Merging them into the summary, fixing what has
changed and dropping what's stale is the rewrite's job (see
MessageService.rewrite_memory), which a small model does far more reliably
in one go than through many small edits.
"""
from __future__ import annotations
import asyncio
from datetime import datetime, UTC
import yfinance as yf

from db.store import Store

# Longest fact the model may save: one fact, not a summary
MAX_FACT_LENGTH = 300

# The tools MemoryTools offers. They're built per reply, so this is how
# startup can list them before any reply exists.
TOOL_NAMES = ("remember", "open_account", "buy_stock", "account_summary")


def _fact(arguments: dict) -> str:
    """The fact argument, checked. Raises ValueError with a message for the model."""
    return clean_fact(str(arguments.get("fact") or ""))


def clean_fact(text: str) -> str:
    """
    One fact, ready to save as a "- " bullet: a leading bullet and any
    newlines are dropped. Raises ValueError if it's empty or too long.
    Shared by the remember tool and memory extraction, so both save facts
    the same way.
    """
    fact = " ".join(text.strip().lstrip("-*• ").split())
    if not fact:
        raise ValueError("fact is missing or empty.")
    if len(fact) > MAX_FACT_LENGTH:
        raise ValueError(
            f"fact is {len(fact)} characters; keep it to one fact, under {MAX_FACT_LENGTH}."
        )
    return fact


def _get_share_price_cents(symbol: str) -> int | None:
    """
    The latest price for symbol, in cents, or None if it can't be found.
    Blocks while it fetches: call it with asyncio.to_thread from async code.
    """
    try:
        ticker = yf.Ticker(symbol)
        # Today's data; empty if the symbol is invalid (or, rarely, before the market opens)
        data = ticker.history(period="1d")
        if not data.empty:
            price = float(data["Close"].iloc[-1])
        else:
            # Fallback: the regular market price from the ticker info
            price = ticker.info.get("regularMarketPrice")
    except Exception:
        return None
    if price is None or price <= 0:
        return None
    # round, not int: 150.29 * 100 is 15028.999... in floating point
    return round(float(price) * 100)


def _dollars(cents: int) -> str:
    """12345 -> "$123.45"; negative amounts as "-$123.45"."""
    sign = "-" if cents < 0 else ""
    return f"{sign}${abs(cents) / 100:,.2f}"


def _change(value_cents: int, cost_cents: int) -> str:
    """Gain or loss of value against cost, e.g. "+$12.00, +4.0%"."""
    diff = value_cents - cost_cents
    sign = "+" if diff >= 0 else "-"
    percent = f", {sign}{abs(diff) / cost_cents:.1%}" if cost_cents else ""
    return f"{sign}${abs(diff) / 100:,.2f}{percent}"


class MemoryTools:
    """
    The memory tool for one reply. Fits LLMService's Tools protocol
    (ollama_tools + call), like MCPService does.
    """

    def __init__(self, store: Store, user_id: int, public: bool) -> None:
        self.store = store
        self.user_id = user_id      # whose memory: the person being answered
        self.public = public        # False in DMs: private memory, only used in DMs

    def ollama_tools(self) -> list[dict]:
        """This toolset's tools, in the format Ollama's chat(tools=...) expects."""
        # The model decides when to call a tool from its description alone
        return [{
            "type": "function",
            "function": {
                "name": "remember",
                "description": (
                    "Save something new and lasting about the person you're replying "
                    "to: their job, a preference, someone in their life, a plan, or a "
                    "change to something you remember (e.g. 'Moved from Denver to "
                    "Austin'). Not small talk, and not what you already remember."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "fact": {
                            "type": "string",
                            "description": "One short, specific line, e.g. 'Works night shifts as a nurse'.",
                        },
                    },
                    "required": ["fact"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "open_account",
                "description": "Open a new account for the user if they don't already have one.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "note": {
                            "type": "string",
                            "description": "An optional note for the initial cash entry.",
                        },
                    },
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "buy_stock",
                "description": (
                    "Buy shares of a stock for the person you're replying to, at the "
                    "current market price, using their account's cash. They need an "
                    "account first (open_account)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "symbol": {
                            "type": "string",
                            "description": "The ticker symbol of the stock to buy, e.g. AAPL.",
                        },
                        "share_quantity": {
                            "type": "integer",
                            "description": "The number of shares to buy.",
                        },
                    },
                    "required": ["symbol", "share_quantity"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "account_summary",
                "description": (
                    "Look up the account of the person you're replying to: their cash, "
                    "the stocks they hold with current prices and gains or losses, and "
                    "the account's total value."
                ),
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        }]

    async def call(self, name: str, arguments: dict) -> str:
        """
        Runs the tool and returns its result as text. Anything wrong with the
        call comes back as text too, so the model can correct itself.
        """
        # Each tool checks only its own arguments. A missing or wrong argument
        # comes back as an error the model can read, never as an exception.
        try:
            if name == "remember":
                return self.remember(arguments)
            if name == "open_account":
                return self.open_account(arguments)
            if name == "buy_stock":
                return await self.buy_stock(arguments)
            if name == "account_summary":
                return await self.account_summary()
        except ValueError as e:
            return f"Error: {e}"
        return f"Error: there's no memory tool called '{name}'."

    def remember(self, arguments: dict) -> str:
        fact = _fact(arguments)
        self.store.append_memory_fact(self.user_id, self.public, fact)
        return "Saved."

    def open_account(self, arguments: dict) -> str:
        # Implementation for opening an account goes here
        if self._has_account():
            return "Account already exists."
        self.store.add_cash(self.user_id, 10000000, arguments.get("note"))
        return "Account opened."

    async def buy_stock(self, arguments: dict) -> str:
        symbol = str(arguments.get("symbol") or "").strip().upper()
        if not symbol:
            raise ValueError("symbol is missing: give a ticker symbol, e.g. AAPL.")
        share_quantity = arguments.get("share_quantity")
        # bool is a subclass of int, and the model sometimes sends numbers as text
        if (
            isinstance(share_quantity, bool)
            or not isinstance(share_quantity, (int, float))
            or share_quantity <= 0
        ):
            raise ValueError("share_quantity must be a positive number of shares, e.g. 5.")

        if not self._has_account():
            return "The user doesn't have an account yet; open one first."

        # The price comes before anything is saved, so a made-up symbol leaves no trace.
        # yfinance blocks while it fetches, so it runs off the event loop.
        price_cents = await asyncio.to_thread(_get_share_price_cents, symbol)
        if price_cents is None:
            return f"Couldn't get a price for {symbol}, so nothing was bought. Check the symbol."

        timestamp = datetime.now(UTC)
        ticker_id = self.store.get_or_create_ticker(symbol)
        # A real price that was seen, so it's kept even if the buy is refused below
        price_history_id = self.store.add_price_history(ticker_id, price_cents, timestamp)

        total_cents = round(price_cents * share_quantity)
        balance_cents = self.store.cash_balance(self.user_id)
        if total_cents > balance_cents:
            return (
                f"Insufficient funds: {share_quantity} {symbol} at ${price_cents / 100:,.2f} "
                f"costs ${total_cents / 100:,.2f}, but the user has ${balance_cents / 100:,.2f}."
            )

        self.store.record_purchase(
            user_id=self.user_id,
            ticker_id=ticker_id,
            share_quantity=share_quantity,
            share_price_cents=price_cents,
            total_cents=total_cents,
            price_history_id=price_history_id,
            timestamp=timestamp,
            note=f"Bought {share_quantity} {symbol}",
        )
        return (
            f"Bought {share_quantity} {symbol} at ${price_cents / 100:,.2f} for "
            f"${total_cents / 100:,.2f}. Cash left: ${(balance_cents - total_cents) / 100:,.2f}."
        )
    
    async def account_summary(self) -> str:
        if not self._has_account():
            return "The user doesn't have an account yet; open one first."
        cash_cents = self.store.cash_balance(self.user_id)
        holdings = self.store.get_holdings(self.user_id)
        lines = [f"Cash: {_dollars(cash_cents)}"]
        if not holdings:
            lines.append("Holdings: none")
            lines.append(f"Total value: {_dollars(cash_cents)}")
            return "\n".join(lines)

        # Every price at once, off the event loop: yfinance blocks while it fetches
        prices = await asyncio.gather(*(
            asyncio.to_thread(_get_share_price_cents, symbol) for symbol, _, _ in holdings
        ))

        lines.append("Holdings:")
        value_cents = cost_cents = 0
        missing: list[str] = []
        for (symbol, shares, cost), price in zip(holdings, prices):
            average = round(cost / shares)
            if price is None:
                # Can't value it, so it's left out of the totals rather than guessed
                missing.append(symbol)
                lines.append(
                    f"- {symbol}: {shares:g} shares, average cost {_dollars(average)}, "
                    f"current price unavailable"
                )
                continue
            value = round(price * shares)
            value_cents += value
            cost_cents += cost
            lines.append(
                f"- {symbol}: {shares:g} shares at {_dollars(price)} = {_dollars(value)} "
                f"(average cost {_dollars(average)}, {_change(value, cost)})"
            )

        lines.append(f"Stocks value: {_dollars(value_cents)} ({_change(value_cents, cost_cents)})")
        lines.append(f"Total value: {_dollars(cash_cents + value_cents)}")
        if missing:
            lines.append(f"Not counted in the totals, price unavailable: {', '.join(missing)}")
        return "\n".join(lines)

    def _has_account(self) -> bool:
        # Implementation for checking if the user has an account goes here
        entries = self.store.get_cash(self.user_id)
        return bool(entries)
    


