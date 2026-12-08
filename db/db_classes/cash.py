from __future__ import annotations

from datetime import datetime, UTC
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.db_classes.base import Base

if TYPE_CHECKING:            # for type hints only, so the files don't import each other
    from db.db_classes.user import User


class Cash(Base):
    """Money moving into (+) or out of (−) a user's account. Trades are in the ledger."""

    __tablename__ = "cash"
    __table_args__ = (CheckConstraint("amount_cents != 0", name="nonzero_amount"),)

    cash_id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"), index=True)  # no unique
    asset_amount_cents: Mapped[int] = mapped_column()
    liability_ammount_cents: Mapped[int] = mapped_column()
    note: Mapped[str | None] = mapped_column(String(100))   # "starting cash", "deposit", ...
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))

    user: Mapped[User] = relationship(back_populates="cash_entries")
    