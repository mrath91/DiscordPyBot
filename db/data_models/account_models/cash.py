from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.data_models.base import Base

if TYPE_CHECKING:            # for type hints only, so the files don't import each other
    from db.data_models.chat_models.user import User


class Cash(Base):
    """
    Money moving into (+) or out of (−) a user's account: starting cash,
    deposits, withdrawals, fees, and each trade's cost or proceeds (recorded
    with its ledger entry). Cash on hand is the sum of these amounts.
    """

    __tablename__ = "cash"
    __table_args__ = (
        # A movement of zero changes nothing, so it's always a mistake
        CheckConstraint("amount_cents != 0", name="nonzero_amount"),
    )

    cash_id: Mapped[int] = mapped_column(primary_key=True)
    # A user has many entries; their sum is the money they've put in
    user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"), index=True)
    # Positive = money in, negative = money out, in cents ($12.34 = 1234)
    amount_cents: Mapped[int]
    note: Mapped[str | None] = mapped_column(String(100))   # e.g. "starting cash", "deposit"
    transaction_date: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))

    user: Mapped[User] = relationship(back_populates="cash_entries")
