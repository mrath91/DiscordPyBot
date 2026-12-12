from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.data_models.base import Base

if TYPE_CHECKING:            # for type hints only, so the files don't import each other
    from db.data_models.account_models.ticker import Ticker
    from db.data_models.account_models.ledger import Ledger


class PriceHistory(Base):
    """One price seen for a ticker, and when."""

    __tablename__ = "price_history"
    __table_args__ = (
        # The common query is a ticker's latest price, so index both together
        Index("ix_price_history_ticker_time", "ticker_id", "timestamp"),
    )

    row_id: Mapped[int] = mapped_column(primary_key=True)
    ticker_id: Mapped[int] = mapped_column(ForeignKey("tickers.ticker_id"))
    # In cents, like the ledger ($12.34 = 1234)
    price_cents: Mapped[int]
    timestamp: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))

    ticker: Mapped[Ticker] = relationship(back_populates="price_history")
    ledger_entries: Mapped[list[Ledger]] = relationship(back_populates="price_history")
