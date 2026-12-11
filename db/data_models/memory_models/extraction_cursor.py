from __future__ import annotations

from sqlalchemy import BigInteger, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from db.data_models.base import Base


class ExtractionCursor(Base):
    """
    How far memory extraction has read in one channel: every message up to and
    including last_message_id has been read for facts about the people in it.

    Its own table, not a column on channels, so an existing database gets it
    from create_all without changing the channels table.
    """

    __tablename__ = "memory_extraction_cursors"

    channel_id: Mapped[int] = mapped_column(
        ForeignKey("channels.channel_id"), primary_key=True, autoincrement=False
    )
    # A message's discord_id. Discord IDs increase over time, so everything
    # after this one hasn't been read yet.
    last_message_id: Mapped[int] = mapped_column(BigInteger)
