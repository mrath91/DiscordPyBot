from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.data_models.base import Base

if TYPE_CHECKING:            # for type hints only, so the two files don't import each other
    from db.data_models.chat_models.user import User


class Memory(Base):
    """
    What the bot remembers about one user, public or private: a markdown
    summary, plus any new facts appended below it since it was last rewritten.

    The chat model only appends facts ("- Has a cat named Miso"). A background
    job then rewrites the whole thing into a clean summary, merging them in.
    """

    __tablename__ = "memory_summaries"
    __table_args__ = (
        # One public and one private memory per user. Also the index every
        # reply uses to load it.
        UniqueConstraint("user_id", "public"),
    )

    # Integer, not BigInteger: SQLite only numbers rows itself for INTEGER PRIMARY KEY
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"))
    # False = private (learned in DMs, only used in DMs). Private is the safer default.
    public: Mapped[bool] = mapped_column(default=False)
    # The summary, then the facts appended since the last rewrite, newest last
    content: Mapped[str] = mapped_column(Text, default="")
    # How many facts were appended since the last rewrite: when to rewrite next
    new_facts: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(
        default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC)
    )

    user: Mapped[User] = relationship(back_populates="memories")
