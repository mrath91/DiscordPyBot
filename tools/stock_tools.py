"""
The tools the chat model calls for public stock data: current prices, price
history and comparisons. No user is involved, so one instance serves every
reply (see __main__.py).

get_share_price_cents is also what the trading-account tools price trades
with, so both always see the same price for a symbol.
"""
from __future__ import annotations
import asyncio
import threading
import time

import yfinance as yf

from utils.money import format_cents

# The tools StockTools offers, for startup to list
TOOL_NAMES = ("get_stock_prices", "get_stock_histories", "compare_stocks")

_SYMBOL = {"type": "string", "description": "The stock's ticker symbol, e.g. AAPL."}

# The periods yfinance accepts for history, and the spacing of the rows for
# each. Longer periods get wider spacing, so no stock's history runs past
# about 130 rows and a few stocks at once still fit the model's context.
_PERIOD_INTERVALS = {
    "1d": "1d", "5d": "1d", "1mo": "1d", "3mo": "1d", "6mo": "1d",
    "ytd": "1wk", "1y": "1wk", "2y": "1wk",
    "5y": "1mo", "10y": "1mo",
    "max": "3mo",
}
_PERIODS = tuple(_PERIOD_INTERVALS)
_INTERVAL_NAMES = {"1d": "daily", "1wk": "weekly", "1mo": "monthly", "3mo": "quarterly"}
# Most stocks one history call returns, to keep its result a sensible size
MAX_HISTORY_SYMBOLS = 5


# How long a fetched price is reused before asking yfinance again. One trade
# looks a price up several times (the trade, the margin check, the report),
# and scheduled reports look up the same stocks for everyone: within this
# window they all get one fetch, and so all see the same price.
PRICE_CACHE_SECONDS = 60

# symbol -> (price in cents, when it was fetched, by time.monotonic)
_price_cache: dict[str, tuple[int, float]] = {}
# One lock per symbol: when several threads want the same price at once,
# the first fetches it and the rest wait and then read it from the cache.
# Different symbols are still fetched in parallel.
_symbol_locks: dict[str, threading.Lock] = {}
_symbol_locks_guard = threading.Lock()


def get_share_price_cents(symbol: str) -> int | None:
    """
    The latest price for symbol, in cents, or None if it can't be found.
    A price fetched in the last PRICE_CACHE_SECONDS is reused. Blocks while
    it fetches: call it with asyncio.to_thread from async code.
    """
    symbol = symbol.strip().upper()
    with _symbol_locks_guard:
        lock = _symbol_locks.setdefault(symbol, threading.Lock())
    with lock:
        cached = _price_cache.get(symbol)
        if cached is not None and time.monotonic() - cached[1] < PRICE_CACHE_SECONDS:
            return cached[0]
        price = _fetch_price_cents(symbol)
        # Only real prices are kept: a failed lookup is tried again next time
        if price is not None:
            _price_cache[symbol] = (price, time.monotonic())
        return price


def _fetch_price_cents(symbol: str) -> int | None:
    """The latest price for symbol from yfinance, in cents, or None. Blocks; no cache."""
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


def _symbol(value) -> str:
    """A ticker symbol argument, checked. Raises ValueError with a message for the model."""
    symbol = str(value or "").strip().upper()
    if not symbol:
        raise ValueError("symbol is missing: give a ticker symbol, e.g. AAPL.")
    return symbol


def _symbols(value) -> list[str]:
    """
    A list-of-symbols argument, checked, with duplicates removed. Raises
    ValueError with a message for the model.
    """
    # The model sometimes sends one symbol, or a comma-separated string
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list) or not value:
        raise ValueError("symbols must be a list of ticker symbols, e.g. [\"AAPL\", \"MSFT\"].")
    return list(dict.fromkeys(_symbol(s) for s in value))


def _history_csv(symbol: str, period: str) -> str:
    """
    symbol's price history over period, as CSV headed by the symbol, so
    several can be told apart in one result. Blocks while it fetches.
    """
    interval = _PERIOD_INTERVALS[period]
    try:
        data = yf.Ticker(symbol).history(period=period, interval=interval)
    except Exception as e:
        return f"{symbol}: couldn't get its history ({e})."
    if data.empty:
        return f"{symbol}: no history found over {period}."
    # Only the columns worth reading: Dividends and Stock Splits are almost
    # always 0. Two decimals are plenty for prices.
    data = data[["Open", "High", "Low", "Close", "Volume"]].round(2)
    # Dates only: the index's times and timezone are the same on every row
    data.index = data.index.strftime("%Y-%m-%d")
    data.index.name = "Date"
    return f"{symbol} ({_INTERVAL_NAMES[interval]}, {period}):\n{data.to_csv()}"


class StockTools:
    """
    Public stock-data tools. Fits LLMService's Tools protocol
    (ollama_tools + call), like every toolset in tools/.
    """

    def ollama_tools(self) -> list[dict]:
        """This toolset's tools, in the format Ollama's chat(tools=...) expects."""
        # The model decides when to call a tool from its description alone
        return [{
            "type": "function",
            "function": {
                "name": "get_stock_prices",
                "description": "Get the current prices of one or more stocks at once, in USD.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "symbols": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "The stocks' ticker symbols, e.g. [\"AAPL\", \"MSFT\"].",
                        },
                    },
                    "required": ["symbols"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_stock_histories",
                "description": (
                    "Get one or more stocks' price history (open, high, low, close, volume) over "
                    "a period, as CSV: daily rows up to 6mo, weekly up to 2y, monthly or "
                    f"quarterly beyond. At most {MAX_HISTORY_SYMBOLS} stocks per call."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "symbols": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "The stocks' ticker symbols, e.g. [\"AAPL\", \"MSFT\"].",
                        },
                        "period": {
                            "type": "string",
                            "enum": list(_PERIODS),
                            "description": "How far back to go. Defaults to 1mo.",
                        },
                    },
                    "required": ["symbols"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "compare_stocks",
                "description": "Compare the current prices of two stocks.",
                "parameters": {
                    "type": "object",
                    "properties": {"symbol1": _SYMBOL, "symbol2": _SYMBOL},
                    "required": ["symbol1", "symbol2"],
                },
            },
        }]

    async def call(self, name: str, arguments: dict) -> str:
        """
        Runs the tool and returns its result as text. Anything wrong with the
        call comes back as text too, so the model can correct itself.
        """
        try:
            if name == "get_stock_prices":
                return await self.get_stock_prices(_symbols(arguments.get("symbols")))
            if name == "get_stock_histories":
                return await self.get_stock_histories(
                    _symbols(arguments.get("symbols")), arguments.get("period") or "1mo"
                )
            if name == "compare_stocks":
                return await self.compare_stocks(
                    _symbol(arguments.get("symbol1")), _symbol(arguments.get("symbol2"))
                )
        except ValueError as e:
            return f"Error: {e}"
        return f"Error: there's no stock tool called '{name}'."

    async def _prices(self, symbols: list[str]) -> list[int | None]:
        """Each symbol's price in cents (None if unavailable), fetched at once off the event loop."""
        return list(await asyncio.gather(*(
            asyncio.to_thread(get_share_price_cents, symbol) for symbol in symbols
        )))

    async def get_stock_prices(self, symbols: list[str]) -> str:
        prices = await self._prices(symbols)
        return "\n".join(
            f"{symbol}: {format_cents(price)}" if price is not None else f"{symbol}: no price found"
            for symbol, price in zip(symbols, prices)
        )

    async def get_stock_histories(self, symbols: list[str], period: str) -> str:
        if period not in _PERIODS:
            raise ValueError(f"period must be one of {', '.join(_PERIODS)}.")
        if len(symbols) > MAX_HISTORY_SYMBOLS:
            raise ValueError(
                f"at most {MAX_HISTORY_SYMBOLS} stocks per call; split them over several calls."
            )
        # Every stock at once, each fetch in its own thread
        results = await asyncio.gather(*(
            asyncio.to_thread(_history_csv, symbol, period) for symbol in symbols
        ))
        # A blank line between stocks, so each CSV ends clearly
        return "\n\n".join(result.strip() for result in results)

    async def compare_stocks(self, symbol1: str, symbol2: str) -> str:
        price1, price2 = await self._prices([symbol1, symbol2])
        missing = [s for s, p in ((symbol1, price1), (symbol2, price2)) if p is None]
        if missing:
            return f"Couldn't get a price for {' or '.join(missing)}, so they can't be compared."
        first, second = f"{symbol1} ({format_cents(price1)})", f"{symbol2} ({format_cents(price2)})"
        if price1 == price2:
            return f"{symbol1} and {symbol2} have the same price ({format_cents(price1)})."
        return f"{first} is {'higher' if price1 > price2 else 'lower'} than {second}."
