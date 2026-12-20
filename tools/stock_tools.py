"""
The tools the chat model calls for public stock data: current prices, price
history and comparisons. No user is involved, but a fresh instance is made
for every reply (see MessageService), because the history tool leaves a
finished table behind for that reply to post.

get_share_price_cents is also what the trading-account tools price trades
with, so both always see the same price for a symbol.
"""
from __future__ import annotations
import asyncio
import threading
import time

import yfinance as yf

from dataclasses import dataclass

from utils.money import format_cents, format_dollars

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


@dataclass
class _Row:
    """One row of a stock's history: a day, week, month or quarter."""
    date: str
    open: float
    high: float
    low: float
    close: float
    volume: int


@dataclass
class _History:
    """One stock's price over a period: every row, and what's worth saying about them."""
    symbol: str
    rows: list[_Row]
    first_date: str
    last_date: str
    start: float        # the first row's open: the price when the period began
    end: float          # the last row's close: the latest price in it
    high: float
    high_date: str
    low: float
    low_date: str

    @property
    def change(self) -> float:
        return self.end - self.start

    @property
    def change_pct(self) -> float:
        return self.change / self.start * 100 if self.start else 0.0


def _history(symbol: str, period: str) -> _History | str:
    """
    symbol's price history over period, summarized, or a message saying
    why there isn't one. Blocks while it fetches.
    """
    try:
        data = yf.Ticker(symbol).history(period=period, interval=_PERIOD_INTERVALS[period])
    except Exception as e:
        return f"{symbol}: couldn't get its history ({e})."
    if data.empty:
        return f"{symbol}: no history found over {period}."
    dates = data.index.strftime("%Y-%m-%d")
    high_at, low_at = data["High"].to_numpy().argmax(), data["Low"].to_numpy().argmin()
    return _History(
        symbol=symbol,
        rows=[
            _Row(date, float(r.Open), float(r.High), float(r.Low), float(r.Close), int(r.Volume))
            for date, r in zip(dates, data.itertuples())
        ],
        first_date=dates[0],
        last_date=dates[-1],
        start=float(data["Open"].iloc[0]),
        end=float(data["Close"].iloc[-1]),
        high=float(data["High"].iloc[high_at]),
        high_date=dates[high_at],
        low=float(data["Low"].iloc[low_at]),
        low_date=dates[low_at],
    )


def _history_text(h: _History) -> str:
    """One stock's summary as a line the model can read and quote."""
    return (
        f"{h.symbol}: {h.first_date} to {h.last_date}, started at {format_dollars(h.start)}, "
        f"ended at {format_dollars(h.end)}, change {format_dollars(h.change, signed=True)} "
        f"({h.change_pct:+.1f}%); high {format_dollars(h.high)} on {h.high_date}, "
        f"low {format_dollars(h.low)} on {h.low_date}."
    )


# Rows per code block in a history table. Each row is about 70 characters,
# so a block stays well inside Discord's 2,000-character message limit, and
# a month of daily rows (about 21 trading days) fits in one message.
_HISTORY_ROWS_PER_BLOCK = 25


def _volume(shares: int) -> str:
    """52_300_000 -> "52.3M": full share counts would make the table too wide."""
    for size, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if shares >= size:
            return f"{shares / size:.1f}{suffix}"
    return str(shares)


def _history_table(h: _History, period: str) -> list[str]:
    """
    One stock's history as Discord messages, ready to post as they are: a
    row per date in code blocks, which Discord shows in a monospace font so
    the columns line up. A long history is split over several messages,
    each a complete block. Change % is each row's close against the row
    before's (the first row's against its own open).
    """
    columns = ["Date", "Open", "High", "Low", "Close", "Change", "Volume"]
    cells = [columns]
    previous = h.rows[0].open
    for row in h.rows:
        change = (row.close - previous) / previous * 100 if previous else 0.0
        cells.append([
            row.date,
            f"{row.open:,.2f}",
            f"{row.high:,.2f}",
            f"{row.low:,.2f}",
            f"{row.close:,.2f}",
            f"{change:+.1f}%",
            _volume(row.volume),
        ])
        previous = row.close
    widths = [max(len(row[i]) for row in cells) for i in range(len(columns))]
    lines = [
        "  ".join(cell.ljust(widths[i]) if i == 0 else cell.rjust(widths[i]) for i, cell in enumerate(row))
        for row in cells
    ]
    header, body = lines[0], lines[1:]

    interval = _INTERVAL_NAMES[_PERIOD_INTERVALS[period]]
    title = (
        f"**{h.symbol}: {period}** ({interval}) {format_dollars(h.start)} to {format_dollars(h.end)}, "
        f"{format_dollars(h.change, signed=True)} ({h.change_pct:+.1f}%)"
    )
    messages = []
    for start in range(0, len(body), _HISTORY_ROWS_PER_BLOCK):
        chunk = body[start:start + _HISTORY_ROWS_PER_BLOCK]
        heading = title if start == 0 else f"**{h.symbol}: {period}** (continued)"
        messages.append(f"{heading}\n```\n{header}\n" + "\n".join(chunk) + "\n```")
    return messages


class StockTools:
    """
    Public stock-data tools for one reply. Fits LLMService's Tools protocol
    (ollama_tools + call), like every toolset in tools/.
    """

    def __init__(self) -> None:
        # Finished, Discord-ready messages (history tables) to post after the
        # model's reply, as is, in order.
        # The model only comments on them, so their layout never depends on it.
        self.reports: list[str] = []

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
                    "Get how one or more stocks did over a period: start and end price, "
                    "change, and the high and low with their dates. A table of every row is posted "
                    f"for them after your reply. At most {MAX_HISTORY_SYMBOLS} stocks per call."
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
            asyncio.to_thread(_history, symbol, period) for symbol in symbols
        ))
        histories = [r for r in results if isinstance(r, _History)]
        # Failures are plain messages, reported to the model alongside the rest
        parts = [_history_text(r) if isinstance(r, _History) else r for r in results]
        for history in histories:
            self.reports.extend(_history_table(history, period))
        if histories:
            parts.append(
                "A table of every row is posted to the user automatically right after your "
                "reply. Don't repeat it: no tables or lists of the numbers. Reply with a sentence "
                "or two on what stands out."
            )
        return "\n".join(parts)

    async def compare_stocks(self, symbol1: str, symbol2: str) -> str:
        price1, price2 = await self._prices([symbol1, symbol2])
        missing = [s for s, p in ((symbol1, price1), (symbol2, price2)) if p is None]
        if missing:
            return f"Couldn't get a price for {' or '.join(missing)}, so they can't be compared."
        first, second = f"{symbol1} ({format_cents(price1)})", f"{symbol2} ({format_cents(price2)})"
        if price1 == price2:
            return f"{symbol1} and {symbol2} have the same price ({format_cents(price1)})."
        return f"{first} is {'higher' if price1 > price2 else 'lower'} than {second}."
