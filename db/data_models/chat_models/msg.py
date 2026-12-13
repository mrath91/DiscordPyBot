from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, ForeignKey, Index, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.data_models.base import Base

if TYPE_CHECKING:
    from db.data_models.chat_models.channel import Channel
    from db.data_models.chat_models.user import User


class Msg(Base):
    """One message in a channel, from a person or from the bot."""

    __tablename__ = "messages"
    __table_args__ = (
        # The query run for every reply: the last N messages in a channel.
        # Discord IDs increase over time, so sorting by them is sorting by time.
        Index("ix_messages_channel_recent", "channel_id", "discord_id"),
    )

    discord_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channels.channel_id"))
    author_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"), index=True)
    # The author's display name when they sent it, so old transcripts don't change
    # when someone renames
    author_name: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    from_bot: Mapped[bool] = mapped_column(default=False)
    # Only the bot's replies have one; people's messages leave it empty
    reply_to_id: Mapped[int | None] = mapped_column(ForeignKey("users.user_id"))
    # Stored in UTC. SQLite drops the timezone, so it reads back without one.
    sent_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    # True for messages memory extraction must skip (e.g. trading-account talk)
    exclude_from_memory: Mapped[bool] = mapped_column(default=False)

    channel: Mapped[Channel] = relationship(back_populates="messages")
    # Two foreign keys point at users, so each relationship names its column
    author: Mapped[User] = relationship(back_populates="messages", foreign_keys=[author_id])
    reply_to: Mapped[User | None] = relationship(foreign_keys=[reply_to_id])
