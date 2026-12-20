"""
The tools the chat model calls to run the play-money trading account of the
person it's talking to: open it, buy, sell, short and cover stocks, and look
up its summary.

Built fresh for every reply, bound to that reply's user. The model only ever
supplies the trade, never whose account it is, so it can't trade in anyone
else's.
"""
from __future__ import annotations
import asyncio
import math
from dataclasses import dataclass
from datetime import datetime, time, tzinfo, UTC

import pandas as pd

from db.store import Store
from tools.stock_tools import get_share_price_cents
from utils.money import format_cents, format_dollars

# The tools AccountTools offers. They're built per reply, so this is how
# startup can list them before any reply exists.
TOOL_NAMES = (
    "open_account", "buy_stock", "sell_stock", "short_stock", "cover_short", "account_summary",
)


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
                        "description": "How many shares, e.g. 5. Fractional shares are allowed, e.g. 0.5.",
                    },
                },
                "required": ["symbol", "share_quantity"],
            },
        },
    }


# Rows per code block in a Discord report. Each row is under 60 characters, so
# a block stays well inside Discord's 2,000-character message limit.
_REPORT_ROWS_PER_BLOCK = 25


def _discord_report(rows: list[dict], totals: dict, missing: list[str]) -> list[str]:
    """
    The account summary as Discord messages, ready to post as they are: totals,
    then positions, in code blocks, which Discord shows in a monospace font so
    the columns line up. (Discord doesn't display markdown tables.) Long
    position lists are split over several messages, each a complete block.
    """
    labels = [
        ("Cash", format_dollars(totals["cash"])),
        ("Long value", format_dollars(totals["long_value"])),
        ("Short to cover", format_dollars(totals["short_value_to_cover"])),
        ("Unrealized P/L", format_dollars(totals["unrealized_pl"], signed=True)),
        ("Realized P/L", format_dollars(totals["realized_pl"], signed=True)),
        ("Total value", format_dollars(totals["total_value"])),
    ]
    if "min_cash_to_buy_or_short" in totals:
        labels.append(("Min cash to trade", format_dollars(totals["min_cash_to_buy_or_short"])))
    label_width = max(len(label) for label, _ in labels)
    value_width = max(len(value) for _, value in labels)
    summary = "\n".join(f"{label:<{label_width}}  {value:>{value_width}}" for label, value in labels)

    time = datetime.now(UTC).strftime("%H:%M UTC")
    messages = [f"**Account summary** (prices as of {time})\n```\n{summary}\n```"]

    columns = ["Ticker", "Shares", "Avg Cost", "Last Close", "Price", "Value", "P/L", "P/L %"]
    for side, title in (("long", "Owned"), ("short", "Short")):
        side_rows = [r for r in rows if r["side"] == side]
        if not side_rows:
            continue
        cells = [columns] + [
            [
                r["symbol"],
                f"{r['shares']:g}",
                f"{r['avg_price']:,.2f}",
                "n/a" if pd.isna(r["last_close"]) else f"{r['last_close']:,.2f}",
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


class AccountTools:
    """
    The trading-account tools for one reply. Fits LLMService's Tools protocol
    (ollama_tools + call), like every toolset in tools/.
    """

    def __init__(
        self, store: Store, user_id: int, starting_cash_cents: int, short_margin: float,
        market_timezone: tzinfo,
    ) -> None:
        self.store = store
        self.user_id = user_id      # whose account: the person being answered
        self.starting_cash_cents = starting_cash_cents  # what a new account starts with
        # Cash needed before buying or shorting, as a multiple of all short
        # positions' value. Over 1: AccountService checks it at startup.
        self.short_margin = short_margin
        # The market's timezone: "last close" is the latest close from before today there
        self.market_timezone = market_timezone
        # Finished, Discord-ready reports to post after the model's reply, as is.
        # The model only comments on them, so their layout never depends on it.
        self.reports: list[str] = []
        # Set once any account tool runs, so the exchange is kept out of memory
        self.mem_exclude = False

    def ollama_tools(self) -> list[dict]:
        """This toolset's tools, in the format Ollama's chat(tools=...) expects."""
        # The model decides when to call a tool from its description alone
        return [{
            "type": "function",
            "function": {
                "name": "open_account",
                "description": (
                    "Open a play-money trading account for the person you're replying to, "
                    f"starting with {format_cents(self.starting_cash_cents)} in cash. Only if "
                    "they ask for one; each person can have one."
                ),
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
            "short that stock, use cover_short instead. If they have short positions, their "
            f"cash afterwards must still cover {self.short_margin:.0%} of those positions' value.",
        ),
        _trade_tool(
            "sell_stock",
            "Sell shares the person you're replying to owns, at the current market price. "
            "Only shares they own: to sell shares they don't own, use short_stock. Always "
            "allowed, whatever their cash.",
        ),
        _trade_tool(
            "short_stock",
            "Short a stock for the person you're replying to: sell shares they don't own, "
            "betting the price will fall. The sale's money goes into their cash, and they "
            "must later buy the shares back with cover_short. Only when they don't own that "
            f"stock; their cash must cover {self.short_margin:.0%} of the value of all their "
            "short positions.",
        ),
        _trade_tool(
            "cover_short",
            "Buy back shares the person you're replying to has shorted, at the current "
            "market price, closing some or all of that short position. Always allowed, "
            "whatever their cash.",
        ),
        {
            "type": "function",
            "function": {
                "name": "account_summary",
                "description": (
                    "Look up the account of the person you're replying to: their cash, "
                    "the stocks they own and have shorted with current prices and gains "
                    "or losses, and the account's total value. Only when they want their own "
                    "account's numbers, not whenever accounts are mentioned."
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
            if name == "open_account":
                return self.open_account(arguments)
            if name in _TRADES:
                return await self.trade(name, arguments)
            if name == "account_summary":
                return await self.account_summary()
        except ValueError as e:
            return f"Error: {e}"
        return f"Error: there's no account tool called '{name}'."

    def open_account(self, arguments: dict) -> str:
        # Exclude account info from memory
        self.mem_exclude = True
        if self._has_account():
            return "Account already exists."
        self.store.add_cash(self.user_id, self.starting_cash_cents, arguments.get("note"))
        return "Account opened."

    async def trade(self, kind: str, arguments: dict) -> str:
        """Runs one of the trading tools: buy_stock, sell_stock, short_stock, cover_short."""
        # Exclude account info from memory
        self.mem_exclude = True
        rule = _TRADES[kind]
        symbol = str(arguments.get("symbol") or "").strip().upper()
        if not symbol:
            raise ValueError("symbol is missing: give a ticker symbol, e.g. AAPL.")
        quantity = arguments.get("share_quantity")
        # Small models often send numbers as text ("5"): accept those
        if isinstance(quantity, str):
            try:
                quantity = float(quantity.strip().replace(",", ""))
            except ValueError:
                pass
        # bool is a subclass of int, so it's ruled out explicitly
        if (isinstance(quantity, bool) or not isinstance(quantity, (int, float))
                or not math.isfinite(quantity) or quantity <= 0):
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
        price = await asyncio.to_thread(get_share_price_cents, symbol)
        if price is None:
            return f"Couldn't get a price for {symbol}, so nothing was traded. Check the symbol."

        signed = rule["side"] * quantity
        cash_change = -round(signed * price)    # paying is negative, receiving positive
        if cash_change == 0:
            return "That trade is worth less than a cent; nothing was traded."

        timestamp = datetime.now(UTC)
        ticker_id = self.store.get_or_create_ticker(symbol)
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
            timestamp=timestamp,
            note=f"{rule['verb']} {quantity:g} {symbol}",
        )

        parts = [
            f"{rule['verb']} {_shares(quantity)} of {symbol} at {format_cents(price)} "
            f"({'paid' if cash_change < 0 else 'received'} {format_cents(abs(cash_change))})."
        ]
        realized = round(position.realized_cents - before.realized_cents)
        if not rule["opens"]:
            parts.append(f"Realized {'gain' if realized >= 0 else 'loss'}: {format_cents(abs(realized))}.")
        if position.shares > 0:
            parts.append(f"Now owns {_shares(position.shares)} of {symbol}.")
        elif position.shares < 0:
            parts.append(f"Now short {_shares(-position.shares)} of {symbol}.")
        else:
            parts.append(f"No {symbol} position left.")
        parts.append(f"Cash: {format_cents(cash + cash_change)}.")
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
        afterwards must not go below zero, nor below short_margin times the
        value of every short position (this one included, at its new size).
        """
        # The other short positions, valued at their current prices. If a price
        # can't be had, the average price they were shorted at stands in.
        others = [p for p in positions.values() if p.shares < 0 and p.symbol != symbol]
        prices = await asyncio.gather(*(
            asyncio.to_thread(get_share_price_cents, p.symbol) for p in others
        ))
        other_shorts = sum(
            -p.shares * (current if current is not None else p.average_cents)
            for p, current in zip(others, prices)
        )
        already_short = max(0.0, -positions.get(symbol, Position(symbol)).shares)

        if kind == "buy_stock":
            cash_after = cash - quantity * price
            needed = self.short_margin * other_shorts
            if cash_after >= max(0.0, needed):
                return None
            most = math.floor((cash - max(0.0, needed)) / price)
            reason = (
                f"their cash must stay above {format_cents(round(needed))} to cover their short positions"
                if needed > 0 else f"they have {format_cents(cash)} in cash"
            )
            return (
                f"Not enough cash: {_shares(quantity)} of {symbol} at {format_cents(price)} costs "
                f"{format_cents(round(quantity * price))}, and {reason}. "
                f"They can buy at most {_shares(max(0, most))}."
            )

        # short_stock: the sale's money comes in, and the new short must be covered too
        cash_after = cash + quantity * price
        needed = self.short_margin * (other_shorts + (already_short + quantity) * price)
        if cash_after >= needed:
            return None
        most = math.floor(
            (cash - self.short_margin * (other_shorts + already_short * price)) / ((self.short_margin - 1) * price)
        )
        return (
            f"Not enough cash to short {_shares(quantity)} of {symbol} at {format_cents(price)}: "
            f"afterwards they'd need {format_cents(round(needed))} in cash ({self.short_margin:.0%} of their short "
            f"positions) but would have {format_cents(round(cash_after))}. "
            f"They can short at most {_shares(max(0, most))}."
        )

    async def account_summary(self) -> str:
        """
        The account as two tables the model can read reliably: one row per
        open position, then the account's totals. Amounts are in dollars.
        """
        # Exclude account info from memory
        self.mem_exclude = True
        if not self._has_account():
            return "The user doesn't have an account yet; open one first."
        cash = self.store.cash_balance(self.user_id)
        positions = _positions(self.store.get_trades(self.user_id))
        realized = round(sum(p.realized_cents for p in positions.values()))
        open_positions = sorted((p for p in positions.values() if p.shares), key=lambda p: p.symbol)

        # Every price at once, off the event loop: yfinance blocks while it fetches
        prices = await asyncio.gather(*(
            asyncio.to_thread(get_share_price_cents, p.symbol) for p in open_positions
        ))
        # The closes the bot records each evening (see AccountService.record_daily_close).
        # A stock bought today has none yet, so it shows n/a.
        start_of_today = datetime.combine(
            datetime.now(self.market_timezone).date(), time(), tzinfo=self.market_timezone,
        )
        last_closes = self.store.last_closes([p.symbol for p in open_positions], before=start_of_today)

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
                "last_close": last_closes[position.symbol] / 100 if position.symbol in last_closes else float("nan"),
                "current_price": price / 100 if price is not None else float("nan"),
                "market_value": value / 100,
                "unrealized_pl": (value - cost) / 100,
                "unrealized_pct": (value - cost) / abs(cost) * 100 if cost else 0.0,
            })
        table = pd.DataFrame(rows, columns=[
            "symbol", "side", "shares", "avg_price", "last_close", "current_price",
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
            totals["min_cash_to_buy_or_short"] = self.short_margin * short_value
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
                    "last_close": lambda v: "n/a" if pd.isna(v) else f"{v:.2f}",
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
                f"Short positions need cash of at least {self.short_margin:.0%} of short_value_to_cover "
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
        return self.store.has_account(self.user_id)
