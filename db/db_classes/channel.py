from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, String
from sqlalchemy.orm import Mapped, Session, WriteOnlyMapped, mapped_column, relationship

from db.db_classes.base import Base

if TYPE_CHECKING:
    from db.db_classes.msg import Msg


class Channel(Base):
    """A server channel or a DM."""

    __tablename__ = "channels"

    channel_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    channel_name: Mapped[str | None] = mapped_column(String(100))    # DMs have no name
    is_dm: Mapped[bool] = mapped_column(default=False)
    guild_id: Mapped[int | None] = mapped_column(BigInteger)          # DMs have no server

    # Every message sent here. Write-only, because it grows forever: query it, e.g.
    # session.scalars(channel.messages.select().order_by(Msg.discord_id.desc()).limit(20))
    messages: WriteOnlyMapped[Msg] = relationship(back_populates="channel")

    @classmethod
    def get_by_id(cls, session: Session, channel_id: int) -> Channel | None:
        """The channel with this ID, or None if there isn't one."""
        return session.get(cls, channel_id)
