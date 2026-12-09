from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Index, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.db_classes.base import Base

if TYPE_CHECKING:            # for type hints only, so the two files don't import each other
    from db.db_classes.user import User


class Memory(Base):
    """One remembered fact about a user: a single line of their public or private memory."""

    __tablename__ = "memories"
    __table_args__ = (
        # Every reply loads one person's public or private lines, so index both together
        Index("ix_memories_user_public", "user_id", "public"),
    )

    # Integer, not BigInteger: SQLite only numbers rows itself for INTEGER PRIMARY KEY
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"))
    # False = private (learned in DMs, only used in DMs). Private is the safer default.
    public: Mapped[bool] = mapped_column(default=False)
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC)
    )

    user: Mapped[User] = relationship(back_populates="memories")
