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

from db.store import Store
from tools.account_tools import AccountTools


class AccountService:
    """The trading game's rules, and the account tools built from them."""

    def __init__(self, store: Store, starting_cash_cents: int, short_margin: float) -> None:
        # Checked here, at startup, rather than on the first trade: the tools'
        # "most you can short" works out to a division by (short_margin - 1)
        if short_margin <= 1:
            raise ValueError(f"short_margin ({short_margin}) must be over 1")
        self.store = store
        self.starting_cash_cents = starting_cash_cents  # what a new account starts with
        # Cash needed before buying or shorting, as a multiple of all short positions' value
        self.short_margin = short_margin

    def tools_for(self, user_id: int) -> AccountTools:
        """The account tools for one reply, bound to this person's account."""
        return AccountTools(
            self.store, user_id,
            starting_cash_cents=self.starting_cash_cents, short_margin=self.short_margin,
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
