from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import String
from sqlalchemy.orm import Mapped, WriteOnlyMapped, mapped_column, relationship

from db.data_models.base import Base

if TYPE_CHECKING:            # for type hints only, so the files don't import each other
    from db.data_models.account_models.ledger import Ledger
    from db.data_models.account_models.price_history import PriceHistory


class Ticker(Base):
    """A stock symbol the bot has seen, e.g. AAPL."""

    __tablename__ = "tickers"

    ticker_id: Mapped[int] = mapped_column(primary_key=True)
    ticker: Mapped[str] = mapped_column(String(10), unique=True)

    # Both grow forever, so they're write-only: queried, never loaded whole
    ledger_entries: WriteOnlyMapped[Ledger] = relationship(back_populates="ticker")
    price_history: WriteOnlyMapped[PriceHistory] = relationship(back_populates="ticker")
