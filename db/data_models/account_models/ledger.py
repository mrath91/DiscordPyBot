from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.data_models.base import Base

if TYPE_CHECKING:            # for type hints only, so the files don't import each other
    from db.data_models.account_models.ticker import Ticker
    from db.data_models.chat_models.user import User
    from db.data_models.account_models.price_history import PriceHistory


class Ledger(Base):
    """
    One trade in a user's portfolio. Buys have a positive share_quantity and
    sells a negative one, so a holding is the sum of a ticker's quantities.
    A negative holding is a short position: shares sold without owning them.
    """

    __tablename__ = "ledger"
    __table_args__ = (
        # A trade of zero shares changes nothing, so it's always a mistake
        CheckConstraint("share_quantity != 0", name="nonzero_quantity"),
    )

    transaction_id: Mapped[int] = mapped_column(primary_key=True)
    # Every portfolio lookup filters by user, so index it
    user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"), index=True)
    ticker_id: Mapped[int] = mapped_column(ForeignKey("tickers.ticker_id"))
    # Positive = bought, negative = sold. A float, so fractional shares work.
    share_quantity: Mapped[float] = mapped_column()
    # The price per share at the time of the trade, in cents ($12.34 = 1234)
    share_price_cents: Mapped[int] = mapped_column()
    # The price_history row that price came from, if any
    price_history_id: Mapped[int | None] = mapped_column(ForeignKey("price_history.row_id"))
    transaction_date: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))

    user: Mapped[User] = relationship(back_populates="ledger_entries")
    price_history: Mapped[PriceHistory | None] = relationship(back_populates="ledger_entries")
    ticker: Mapped[Ticker] = relationship(back_populates="ledger_entries")
