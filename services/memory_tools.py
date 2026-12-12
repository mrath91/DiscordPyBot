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
import math
import re
from dataclasses import dataclass
from datetime import datetime, UTC

import pandas as pd
import yfinance as yf

from db.store import Store

# Longest fact the model may save: one fact, not a summary
MAX_FACT_LENGTH = 300

# The tools MemoryTools offers. They're built per reply, so this is how
# startup can list them before any reply exists.
TOOL_NAMES = (
    "remember", "open_account", "buy_stock", "sell_stock", "short_stock", "cover_short",
    "account_summary",
)

# Opening or adding to a position needs cash of at least this many times the
# current value of all short positions (Reg T initial margin: the short sale's
# proceeds plus 50%). That caps shorts at about twice the account's equity.
SHORT_MARGIN = 1.5


def _fact(arguments: dict) -> str:
    """The fact argument, checked. Raises ValueError with a message for the model."""
    return clean_fact(str(arguments.get("fact") or ""))


# What trading-account data looks like in a fact. The account keeps its own
# records, and memory must never hold a copy: it goes stale at once, and the
# model would quote it instead of looking it up. A general interest in
# investing ("Into stock trading", "Follows Tesla news") doesn't match.
_ACCOUNT_PATTERNS = [re.compile(pattern, re.IGNORECASE) for pattern in (
    r"\b[\d,.]+\s+shares?\b",                              # "50 shares of MSFT"
    r"\bshort(ed|ing)\b|\bshort (position|sale|sell)|\bcover(ed|ing)?\b.{0,20}\bshort",
    r"\bportfolio\b",
    r"\b(trading|brokerage|investment|play[- ]?money|paper|stock) account\b",
    r"\baccount (balance|value|summary|total)\b",
    r"\b(cash|account) balance\b",
    r"\$[\d,.]+[kmb]?\b.{0,25}\b(in )?cash\b",                  # "$38,100 in cash"
    r"\b(un)?realized\b|\bP\s?[/&]\s?L\b|\bprofit and loss\b",
    r"\b(long|short|stock|open) positions?\b",
    r"\bholdings?\b",
    r"\b(bought|buys?|buying|sold|sells?|selling|owns?|holds?|invested)\b.{0,30}\b(stocks?|shares?|ETFs?)\b",
)]
# A trade written with a ticker: "Bought 50 MSFT", "Sold 10 shares of TSLA".
# Checked case-sensitively, since tickers are capitals.
_TICKER_TRADE = re.compile(
    r"\b(?i:bought|buy|buys|sold|sell|sells|short|shorted|covered|owns|holds)\b\s+[\d,.]+\s+"
    r"(?i:shares?\s+of\s+)?[A-Z]{1,5}\b"
)


def is_account_fact(text: str) -> bool:
    """Whether text is about the user's trading account, which memory never keeps."""
    return bool(_TICKER_TRADE.search(text)) or any(p.search(text) for p in _ACCOUNT_PATTERNS)


def strip_account_lines(text: str) -> str:
    """text without any line that's about the trading account (for summaries)."""
    return "\n".join(line for line in text.splitlines() if not is_account_fact(line))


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
    if is_account_fact(fact):
        raise ValueError(
            "that's trading account data, which is never saved to memory: the account "
            "keeps its own records. Don't save it; use account_summary when you need it."
        )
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


@dataclass
class Position:
    """
    One stock's position, built by replaying the user's trades in order
    (average-cost method). shares is negative for a short. cost_cents is
    shares times the average price, so it's negative for a short too.
    """
    symbol: str
    shares: float = 0.0
    cost_cents: float = 0.0
    realized_cents: float = 0.0     # gains (+) or losses (-) locked in by selling or covering

    @property
    def average_cents(self) -> float:
        return self.cost_cents / self.shares if self.shares else 0.0

    def apply(self, quantity: float, price_cents: int) -> None:
        """One trade: quantity is positive for a buy, negative for a sell."""
        if self.shares == 0 or (self.shares > 0) == (quantity > 0):
            # Opening or adding to the position: the average cost moves
            self.shares += quantity
            self.cost_cents += quantity * price_cents
            return
        # Reducing it: the part that closes realizes a gain or loss at the average cost
        closing = math.copysign(min(abs(quantity), abs(self.shares)), quantity)
        average = self.average_cents
        self.realized_cents += -closing * (price_cents - average)
        self.shares += closing
        self.cost_cents += closing * average
        if abs(self.shares) < 1e-9:     # float leftovers from fractional shares
            self.shares = self.cost_cents = 0.0
        # Anything past zero opens a position the other way, at this price
        rest = quantity - closing
        if rest:
            self.shares += rest
            self.cost_cents += rest * price_cents


def _positions(trades: list[tuple[str, float, int]]) -> dict[str, Position]:
    """Each symbol's position from the user's trades, oldest first (closed ones included)."""
    positions: dict[str, Position] = {}
    for symbol, quantity, price in trades:
        positions.setdefault(symbol, Position(symbol)).apply(quantity, price)
    return positions


def _shares(quantity: float) -> str:
    """5.0 -> "5 shares", 1 -> "1 share", 0.5 -> "0.5 shares"."""
    return f"{quantity:g} share{'' if quantity == 1 else 's'}"


# What each trading tool does to a position. side is the sign of the
# ledger quantity; opens is True when it adds risk, so margin is checked.
_TRADES = {
    "buy_stock":   {"side": +1, "opens": True,  "verb": "Bought"},
    "sell_stock":  {"side": -1, "opens": False, "verb": "Sold"},
    "short_stock": {"side": -1, "opens": True,  "verb": "Shorted"},
    "cover_short": {"side": +1, "opens": False, "verb": "Covered"},
}


def _trade_tool(name: str, description: str) -> dict:
    """A trading tool's definition: they all take a symbol and a number of shares."""
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description + " They need an account first (open_account).",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {
                        "type": "string",
                        "description": "The stock's ticker symbol, e.g. AAPL.",
                    },
                    "share_quantity": {
                        "type": "number",
                        "description": "How many shares, e.g. 5.",
                    },
                },
                "required": ["symbol", "share_quantity"],
            },
        },
    }


# Rows per code block in a Discord report. Each row is under 60 characters, so
# a block stays well inside Discord's 2,000-character message limit.
_REPORT_ROWS_PER_BLOCK = 25


def _money(dollars: float, signed: bool = False) -> str:
    """1234.5 -> "$1,234.50"; signed adds + or -: "+$1,234.50", "-$3.00"."""
    sign = ("+" if dollars >= 0 else "-") if signed else ("-" if dollars < 0 else "")
    return f"{sign}${abs(dollars):,.2f}"


def _discord_report(rows: list[dict], totals: dict, missing: list[str]) -> list[str]:
    """
    The account summary as Discord messages, ready to post as they are: totals,
    then positions, in code blocks, which Discord shows in a monospace font so
    the columns line up. (Discord doesn't display markdown tables.) Long
    position lists are split over several messages, each a complete block.
    """
    labels = [
        ("Cash", _money(totals["cash"])),
        ("Long value", _money(totals["long_value"])),
        ("Short to cover", _money(totals["short_value_to_cover"])),
        ("Unrealized P/L", _money(totals["unrealized_pl"], signed=True)),
        ("Realized P/L", _money(totals["realized_pl"], signed=True)),
        ("Total value", _money(totals["total_value"])),
    ]
    if "min_cash_to_buy_or_short" in totals:
        labels.append(("Min cash to trade", _money(totals["min_cash_to_buy_or_short"])))
    label_width = max(len(label) for label, _ in labels)
    value_width = max(len(value) for _, value in labels)
    summary = "\n".join(f"{label:<{label_width}}  {value:>{value_width}}" for label, value in labels)

    time = datetime.now(UTC).strftime("%H:%M UTC")
    messages = [f"**Account summary** (prices as of {time})\n```\n{summary}\n```"]

    columns = ["", "Shares", "Avg", "Price", "Value", "P/L", "P/L %"]
    for side, title in (("long", "Owned"), ("short", "Short")):
        side_rows = [r for r in rows if r["side"] == side]
        if not side_rows:
            continue
        cells = [columns] + [
            [
                r["symbol"],
                f"{r['shares']:g}",
                f"{r['avg_price']:,.2f}",
                "n/a" if pd.isna(r["current_price"]) else f"{r['current_price']:,.2f}",
                # A short's value is what it would cost to cover, shown as a positive amount
                f"{abs(r['market_value']):,.2f}",
                f"{r['unrealized_pl']:+,.2f}",
                f"{r['unrealized_pct']:+.1f}%",
            ]
            for r in side_rows
        ]
        widths = [max(len(row[i]) for row in cells) for i in range(len(columns))]
        lines = [
            "  ".join(
                cell.ljust(widths[i]) if i == 0 else cell.rjust(widths[i])
                for i, cell in enumerate(row)
            )
            for row in cells
        ]
        header, body = lines[0], lines[1:]
        for start in range(0, len(body), _REPORT_ROWS_PER_BLOCK):
            chunk = body[start:start + _REPORT_ROWS_PER_BLOCK]
            heading = f"**{title}**" if start == 0 else f"**{title}** (continued)"
            messages.append(f"{heading}\n```\n{header}\n" + "\n".join(chunk) + "\n```")

    if missing:
        messages[-1] += f"\n_No current price for {', '.join(missing)}; counted at average price._"
    return messages


class MemoryTools:
    """
    The memory tool for one reply. Fits LLMService's Tools protocol
    (ollama_tools + call), like MCPService does.
    """

    def __init__(self, store: Store, user_id: int, public: bool) -> None:
        self.store = store
        self.user_id = user_id      # whose memory: the person being answered
        self.public = public        # False in DMs: private memory, only used in DMs
        # Finished, Discord-ready reports to post after the model's reply, as is.
        # The model only comments on them, so their layout never depends on it.
        self.reports: list[str] = []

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
        _trade_tool(
            "buy_stock",
            "Buy shares of a stock for the person you're replying to, at the current "
            "market price, with their account's cash. Only for owning shares: if they're "
            "short that stock, use cover_short instead.",
        ),
        _trade_tool(
            "sell_stock",
            "Sell shares the person you're replying to owns, at the current market price. "
            "Only shares they own: to sell shares they don't own, use short_stock.",
        ),
        _trade_tool(
            "short_stock",
            "Short a stock for the person you're replying to: sell shares they don't own, "
            "betting the price will fall. The sale's money goes into their cash, and they "
            "must later buy the shares back with cover_short. Only when they don't own that "
            "stock; their cash must cover 150% of the value of all their short positions.",
        ),
        _trade_tool(
            "cover_short",
            "Buy back shares the person you're replying to has shorted, at the current "
            "market price, closing some or all of that short position.",
        ),
        {
            "type": "function",
            "function": {
                "name": "account_summary",
                "description": (
                    "Look up the account of the person you're replying to: their cash, "
                    "the stocks they own and have shorted with current prices and gains "
                    "or losses, and the account's total value."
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
            if name in _TRADES:
                return await self.trade(name, arguments)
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

    async def trade(self, kind: str, arguments: dict) -> str:
        """Runs one of the trading tools: buy_stock, sell_stock, short_stock, cover_short."""
        rule = _TRADES[kind]
        symbol = str(arguments.get("symbol") or "").strip().upper()
        if not symbol:
            raise ValueError("symbol is missing: give a ticker symbol, e.g. AAPL.")
        quantity = arguments.get("share_quantity")
        # bool is a subclass of int, and the model sometimes sends numbers as text
        if isinstance(quantity, bool) or not isinstance(quantity, (int, float)) or quantity <= 0:
            raise ValueError("share_quantity must be a positive number of shares, e.g. 5.")

        if not self._has_account():
            return "The user doesn't have an account yet; open one first."

        positions = _positions(self.store.get_trades(self.user_id))
        position = positions.get(symbol, Position(symbol))
        held = position.shares
        # Each tool works on one side of a position and never flips it to the other
        if kind == "buy_stock" and held < 0:
            return f"They're short {_shares(-held)} of {symbol}; use cover_short to buy those back."
        if kind == "short_stock" and held > 0:
            return f"They own {_shares(held)} of {symbol}; use sell_stock to sell shares they own."
        if kind == "sell_stock" and quantity > held:
            if held <= 0:
                return f"They don't own any {symbol}. To sell shares they don't own, use short_stock."
            return f"They only own {_shares(held)} of {symbol}, so they can sell at most that many."
        if kind == "cover_short" and quantity > -held:
            if held >= 0:
                return f"They aren't short {symbol}, so there's nothing to cover."
            return f"They're only short {_shares(-held)} of {symbol}, so they can cover at most that many."

        # The price comes before anything is saved, so a made-up symbol leaves no trace.
        # yfinance blocks while it fetches, so it runs off the event loop.
        price = await asyncio.to_thread(_get_share_price_cents, symbol)
        if price is None:
            return f"Couldn't get a price for {symbol}, so nothing was traded. Check the symbol."

        signed = rule["side"] * quantity
        cash_change = -round(signed * price)    # paying is negative, receiving positive
        if cash_change == 0:
            return "That trade is worth less than a cent; nothing was traded."

        timestamp = datetime.now(UTC)
        ticker_id = self.store.get_or_create_ticker(symbol)
        # A real price that was seen, so it's kept even if the trade is refused below
        price_history_id = self.store.add_price_history(ticker_id, price, timestamp)
        cash = self.store.cash_balance(self.user_id)

        if rule["opens"]:
            refusal = await self._margin_refusal(kind, symbol, quantity, price, cash, positions)
            if refusal:
                return refusal

        before = Position(symbol, position.shares, position.cost_cents, position.realized_cents)
        position.apply(signed, price)
        self.store.record_trade(
            user_id=self.user_id,
            ticker_id=ticker_id,
            share_quantity=signed,
            share_price_cents=price,
            cash_cents=cash_change,
            price_history_id=price_history_id,
            timestamp=timestamp,
            note=f"{rule['verb']} {quantity:g} {symbol}",
        )

        parts = [
            f"{rule['verb']} {_shares(quantity)} of {symbol} at {_dollars(price)} "
            f"({'paid' if cash_change < 0 else 'received'} {_dollars(abs(cash_change))})."
        ]
        realized = round(position.realized_cents - before.realized_cents)
        if not rule["opens"]:
            parts.append(f"Realized {'gain' if realized >= 0 else 'loss'}: {_dollars(abs(realized))}.")
        if position.shares > 0:
            parts.append(f"Now owns {_shares(position.shares)} of {symbol}.")
        elif position.shares < 0:
            parts.append(f"Now short {_shares(-position.shares)} of {symbol}.")
        else:
            parts.append(f"No {symbol} position left.")
        parts.append(f"Cash: {_dollars(cash + cash_change)}.")
        # Builds the updated account report, which is posted after the reply.
        # Its text for the model is dropped: the trade result above is enough.
        await self.account_summary()
        parts.append(
            "The updated account report is posted to the user automatically after your "
            "reply, so don't list their positions or write tables; just confirm the trade."
        )
        return " ".join(parts)

    async def _margin_refusal(
        self, kind: str, symbol: str, quantity: float, price: int, cash: int,
        positions: dict[str, Position],
    ) -> str | None:
        """
        For a buy or short: why it can't go ahead, or None if it can. Cash
        afterwards must not go below zero, nor below SHORT_MARGIN times the
        value of every short position (this one included, at its new size).
        """
        # The other short positions, valued at their current prices. If a price
        # can't be had, the average price they were shorted at stands in.
        others = [p for p in positions.values() if p.shares < 0 and p.symbol != symbol]
        prices = await asyncio.gather(*(
            asyncio.to_thread(_get_share_price_cents, p.symbol) for p in others
        ))
        other_shorts = sum(
            -p.shares * (current if current is not None else p.average_cents)
            for p, current in zip(others, prices)
        )
        already_short = max(0.0, -positions.get(symbol, Position(symbol)).shares)

        if kind == "buy_stock":
            cash_after = cash - quantity * price
            needed = SHORT_MARGIN * other_shorts
            if cash_after >= max(0.0, needed):
                return None
            most = math.floor((cash - max(0.0, needed)) / price)
            reason = (
                f"their cash must stay above {_dollars(round(needed))} to cover their short positions"
                if needed > 0 else f"they have {_dollars(cash)} in cash"
            )
            return (
                f"Not enough cash: {_shares(quantity)} of {symbol} at {_dollars(price)} costs "
                f"{_dollars(round(quantity * price))}, and {reason}. "
                f"They can buy at most {_shares(max(0, most))}."
            )

        # short_stock: the sale's money comes in, and the new short must be covered too
        cash_after = cash + quantity * price
        needed = SHORT_MARGIN * (other_shorts + (already_short + quantity) * price)
        if cash_after >= needed:
            return None
        most = math.floor(
            (cash - SHORT_MARGIN * (other_shorts + already_short * price)) / ((SHORT_MARGIN - 1) * price)
        )
        return (
            f"Not enough cash to short {_shares(quantity)} of {symbol} at {_dollars(price)}: "
            f"afterwards they'd need {_dollars(round(needed))} in cash (150% of their short "
            f"positions) but would have {_dollars(round(cash_after))}. "
            f"They can short at most {_shares(max(0, most))}."
        )

    async def account_summary(self) -> str:
        """
        The account as two tables the model can read reliably: one row per
        open position, then the account's totals. Amounts are in dollars.
        """
        if not self._has_account():
            return "The user doesn't have an account yet; open one first."
        cash = self.store.cash_balance(self.user_id)
        positions = _positions(self.store.get_trades(self.user_id))
        realized = round(sum(p.realized_cents for p in positions.values()))
        open_positions = sorted((p for p in positions.values() if p.shares), key=lambda p: p.symbol)

        # Every price at once, off the event loop: yfinance blocks while it fetches
        prices = await asyncio.gather(*(
            asyncio.to_thread(_get_share_price_cents, p.symbol) for p in open_positions
        ))

        rows = []
        missing: list[str] = []
        for position, price in zip(open_positions, prices):
            cost = position.cost_cents          # negative for a short
            if price is None:
                # No live price: counted at its average price, so the totals neither
                # drop a short's debt nor a holding's worth (and show no gain or loss)
                missing.append(position.symbol)
                value = cost
            else:
                value = position.shares * price  # negative for a short: what it would cost to cover
            rows.append({
                "symbol": position.symbol,
                "side": "long" if position.shares > 0 else "short",
                "shares": abs(position.shares),
                "avg_price": position.average_cents / 100,
                "current_price": price / 100 if price is not None else float("nan"),
                "market_value": value / 100,
                "unrealized_pl": (value - cost) / 100,
                "unrealized_pct": (value - cost) / abs(cost) * 100 if cost else 0.0,
            })
        table = pd.DataFrame(rows, columns=[
            "symbol", "side", "shares", "avg_price", "current_price",
            "market_value", "unrealized_pl", "unrealized_pct",
        ])

        long_value = table.loc[table["side"] == "long", "market_value"].sum()
        # + 0.0 turns the -0.0 from negating an empty sum into 0.0
        short_value = -table.loc[table["side"] == "short", "market_value"].sum() + 0.0
        totals = {
            "cash": cash / 100,
            "long_value": long_value,
            "short_value_to_cover": short_value,
            "unrealized_pl": table["unrealized_pl"].sum(),
            "realized_pl": realized / 100,
            "total_value": cash / 100 + long_value - short_value,
        }
        if short_value:
            totals["min_cash_to_buy_or_short"] = SHORT_MARGIN * short_value
        summary = pd.DataFrame({"item": list(totals), "usd": list(totals.values())})

        parts = ["Account summary. Amounts in USD; market_value is negative for shorts."]
        if table.empty:
            parts.append("Positions: none")
        else:
            parts.append("Positions:\n" + table.to_string(
                index=False,
                na_rep="n/a",
                formatters={
                    "shares": "{:g}".format,
                    "avg_price": "{:.2f}".format,
                    "current_price": lambda v: "n/a" if pd.isna(v) else f"{v:.2f}",
                    "market_value": "{:.2f}".format,
                    "unrealized_pl": "{:+.2f}".format,
                    "unrealized_pct": "{:+.1f}%".format,
                },
            ))
        width = max(len(item) for item in totals)
        parts.append("Totals:\n" + summary.to_string(
            index=False,
            # to_string right-aligns; padding every label to one width left-aligns them
            formatters={"item": lambda v: v.ljust(width), "usd": "{:.2f}".format},
        ))
        if short_value:
            parts.append(
                f"Short positions need cash of at least {SHORT_MARGIN:.0%} of short_value_to_cover "
                "(min_cash_to_buy_or_short) before buying or shorting more."
            )
        if missing:
            parts.append(
                f"No current price for {', '.join(missing)}: counted at avg_price in the totals."
            )

        # Only the latest report is posted, even if the model asks twice
        self.reports = _discord_report(rows, totals, missing)
        parts.append(
            "IMPORTANT: this full report, with every position and total, is posted to the user "
            "automatically right after your reply. Don't repeat it: no tables, no list of "
            "positions, no restating the totals. Reply with one or two sentences on what stands "
            "out (e.g. the biggest gain or loss, or how the account is doing overall)."
        )
        return "\n\n".join(parts)

    def _has_account(self) -> bool:
        # Implementation for checking if the user has an account goes here
        entries = self.store.get_cash(self.user_id)
        return bool(entries)
    


