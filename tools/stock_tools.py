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
TOOL_NAMES = ("get_stock_price", "get_multiple_stock_prices", "get_stock_history", "compare_stocks")

_SYMBOL = {"type": "string", "description": "The stock's ticker symbol, e.g. AAPL."}

# The periods yfinance accepts for history
_PERIODS = ("1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "ytd", "max")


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


def _history_csv(symbol: str, period: str) -> str:
    """symbol's daily history over period as CSV. Blocks while it fetches."""
    try:
        data = yf.Ticker(symbol).history(period=period)
    except Exception as e:
        return f"Couldn't get history for {symbol}: {e}"
    if data.empty:
        return f"No historical data found for {symbol} over {period}."
    # Two decimals are plenty for prices, and keep the result short for the model
    return data.round(2).to_csv()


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
                "name": "get_stock_price",
                "description": "Get the current price of one stock, in USD.",
                "parameters": {
                    "type": "object",
                    "properties": {"symbol": _SYMBOL},
                    "required": ["symbol"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_multiple_stock_prices",
                "description": "Get the current prices of several stocks at once, in USD.",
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
                "name": "get_stock_history",
                "description": (
                    "Get a stock's daily prices (open, high, low, close, volume) over a "
                    "period, as CSV."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "symbol": _SYMBOL,
                        "period": {
                            "type": "string",
                            "enum": list(_PERIODS),
                            "description": "How far back to go. Defaults to 1mo.",
                        },
                    },
                    "required": ["symbol"],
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
            if name == "get_stock_price":
                return await self.get_stock_price(_symbol(arguments.get("symbol")))
            if name == "get_multiple_stock_prices":
                return await self.get_multiple_stock_prices(arguments.get("symbols"))
            if name == "get_stock_history":
                return await self.get_stock_history(
                    _symbol(arguments.get("symbol")), arguments.get("period") or "1mo"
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

    async def get_stock_price(self, symbol: str) -> str:
        [price] = await self._prices([symbol])
        if price is None:
            return f"Couldn't get a price for {symbol}. Check the symbol."
        return f"{symbol}: {format_cents(price)}"

    async def get_multiple_stock_prices(self, symbols) -> str:
        # The model sometimes sends one symbol, or a comma-separated string
        if isinstance(symbols, str):
            symbols = symbols.split(",")
        if not isinstance(symbols, list) or not symbols:
            raise ValueError("symbols must be a list of ticker symbols, e.g. [\"AAPL\", \"MSFT\"].")
        symbols = list(dict.fromkeys(_symbol(s) for s in symbols))
        prices = await self._prices(symbols)
        return "\n".join(
            f"{symbol}: {format_cents(price)}" if price is not None else f"{symbol}: no price found"
            for symbol, price in zip(symbols, prices)
        )

    async def get_stock_history(self, symbol: str, period: str) -> str:
        if period not in _PERIODS:
            raise ValueError(f"period must be one of {', '.join(_PERIODS)}.")
        return await asyncio.to_thread(_history_csv, symbol, period)

    async def compare_stocks(self, symbol1: str, symbol2: str) -> str:
        price1, price2 = await self._prices([symbol1, symbol2])
        missing = [s for s, p in ((symbol1, price1), (symbol2, price2)) if p is None]
        if missing:
            return f"Couldn't get a price for {' or '.join(missing)}, so they can't be compared."
        first, second = f"{symbol1} ({format_cents(price1)})", f"{symbol2} ({format_cents(price2)})"
        if price1 == price2:
            return f"{symbol1} and {symbol2} have the same price ({format_cents(price1)})."
        return f"{first} is {'higher' if price1 > price2 else 'lower'} than {second}."
