from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import JSON, BigInteger, String
from sqlalchemy.ext.mutable import MutableList
from sqlalchemy.orm import Mapped, WriteOnlyMapped, mapped_column, relationship

from db.data_models.base import Base

if TYPE_CHECKING:            # for type hints only, so the files don't import each other
    from db.data_models.account_models.cash import Cash
    from db.data_models.account_models.ledger import Ledger
    from db.data_models.memory_models.memory import Memory
    from db.data_models.chat_models.msg import Msg


class User(Base):
    """A Discord user the bot has seen, including the bot itself."""

    __tablename__ = "users"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    username: Mapped[str] = mapped_column(String(100))
    display_name: Mapped[str] = mapped_column(String(100))
    # Past display names. MutableList so that changes like aliases.append(...) are saved.
    aliases: Mapped[list[str]] = mapped_column(MutableList.as_mutable(JSON), default=list)

    # Every message this user wrote. Write-only, because it grows forever: it can't
    # be loaded all at once by accident, only queried, e.g.
    # session.scalars(user.messages.select().limit(20))
    messages: WriteOnlyMapped[Msg] = relationship(
        back_populates="author", foreign_keys="Msg.author_id"
    )
    # Every remembered fact about this user, public and private
    memories: Mapped[list[Memory]] = relationship(back_populates="user")
    # Every trade this user made. Write-only, like messages: it grows forever.
    ledger_entries: WriteOnlyMapped[Ledger] = relationship(back_populates="user")
    # Every deposit and withdrawal, including starting cash. Write-only: it grows forever.
    cash_entries: WriteOnlyMapped[Cash] = relationship(back_populates="user")
