"""
All reading and writing of the database. The only file that uses sessions:
the rest of the bot calls Store's methods and gets plain model objects back.

    engine = create_db_engine(config.DATA_DIR / "bot.db")
    store = Store(engine)
    user = store.get_or_create_user(1234, "alice", "Alice")
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from sqlalchemy import Engine, create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from db.db_classes import Base, Cash, Channel, Ledger, Memory, Msg, Ticker, User


def create_db_engine(path: Path | str) -> Engine:
    """
    Opens (or creates) the SQLite database at path, with the settings the bot
    relies on, and creates any tables that don't exist yet.

    Pass ":memory:" for a throwaway database, e.g. in tests.
    """
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{path}")

    @event.listens_for(engine, "connect")
    def _configure(dbapi_connection, _record) -> None:
        cursor = dbapi_connection.cursor()
        # SQLite ignores foreign keys unless each connection turns them on
        cursor.execute("PRAGMA foreign_keys=ON")
        # Lets another process (e.g. the MCP server) read while the bot writes
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    # Only creates missing tables: it never changes a table that already exists
    Base.metadata.create_all(engine)
    return engine


class Store:
    """
    Every database query the bot makes, one method each.

    Each method opens its own session, commits when it succeeds (or rolls back
    if it fails) and closes it. Objects it returns stay readable afterwards,
    but their relationships can't be loaded once the session is closed, so
    ask Store for related rows instead (e.g. memory_lines(user_id), not
    user.memories).
    """

    def __init__(self, engine: Engine) -> None:
        # expire_on_commit=False keeps returned objects' columns readable
        # after their session has closed
        self._sessions = sessionmaker(engine, expire_on_commit=False)

    # --- Users ---------------------------------------------------------------

    def get_user(self, user_id: int) -> User | None:
        with self._sessions() as session:
            return session.get(User, user_id)

    def get_or_create_user(self, user_id: int, username: str, display_name: str) -> User:
        """
        The user, with their current names. Created the first time they're
        seen; after that, a display name they've moved away from is kept in
        their aliases.
        """
        with self._sessions.begin() as session:
            user = session.get(User, user_id)
            if user is None:
                user = User(user_id=user_id, username=username, display_name=display_name)
                session.add(user)
            else:
                # Candidate for a User.update_identity method on the model
                if display_name != user.display_name and user.display_name not in user.aliases:
                    user.aliases.append(user.display_name)
                user.username = username
                user.display_name = display_name
            # Only changed values are written, so an unchanged user costs no write
            return user

    # --- Channels ------------------------------------------------------------

    def get_channel(self, channel_id: int) -> Channel | None:
        with self._sessions() as session:
            return session.get(Channel, channel_id)

    def get_or_create_channel(
        self,
        channel_id: int,
        is_dm: bool,
        guild_id: int | None = None,
        channel_name: str | None = None,
    ) -> Channel:
        """The channel, created the first time it's seen. Keeps its name current."""
        with self._sessions.begin() as session:
            channel = session.get(Channel, channel_id)
            if channel is None:
                channel = Channel(
                    channel_id=channel_id, is_dm=is_dm, guild_id=guild_id, channel_name=channel_name
                )
                session.add(channel)
            else:
                channel.channel_name = channel_name
            return channel

    # --- Messages ------------------------------------------------------------

    def get_message(self, discord_id: int) -> Msg | None:
        with self._sessions() as session:
            return session.get(Msg, discord_id)

    def add_message(
        self,
        discord_id: int,
        channel_id: int,
        author_id: int,
        author_name: str,
        content: str,
        from_bot: bool = False,
        reply_to_id: int | None = None,
        sent_at: datetime | None = None,
    ) -> Msg:
        """
        Saves a message. The channel and author must already exist (see
        get_or_create_channel / get_or_create_user), or the foreign keys
        reject it. sent_at defaults to now; pass Discord's time when you have it.
        """
        msg = Msg(
            discord_id=discord_id,
            channel_id=channel_id,
            author_id=author_id,
            author_name=author_name,
            content=content,
            from_bot=from_bot,
            reply_to_id=reply_to_id,
        )
        if sent_at is not None:
            msg.sent_at = sent_at
        with self._sessions.begin() as session:
            session.add(msg)
        return msg

    def delete_message(self, discord_id: int) -> bool:
        """Deletes one message. Returns False if there was no such message."""
        with self._sessions.begin() as session:
            msg = session.get(Msg, discord_id)
            if msg is None:
                return False
            session.delete(msg)
        return True

    def recent_messages(
        self, channel_id: int, limit: int, up_to: int | None = None
    ) -> list[Msg]:
        """
        The channel's last `limit` messages, oldest first (transcript order).
        With up_to (a message's discord_id), the window ends at that message,
        leaving out anything sent after it.
        """
        query = select(Msg).where(Msg.channel_id == channel_id)
        if up_to is not None:
            query = query.where(Msg.discord_id <= up_to)
        with self._sessions() as session:
            newest_first = session.scalars(
                query.order_by(Msg.discord_id.desc()).limit(limit)
            ).all()
        return list(reversed(newest_first))

    # --- Memory --------------------------------------------------------------

    def memory_lines(self, user_id: int, public: bool) -> list[Memory]:
        """The user's public or private memory lines, oldest first."""
        with self._sessions() as session:
            return list(session.scalars(
                select(Memory)
                .where(Memory.user_id == user_id, Memory.public == public)
                .order_by(Memory.id)
            ))

    def add_memory(self, user_id: int, public: bool, content: str) -> Memory:
        """Saves a new memory line; the returned row has its new id."""
        memory = Memory(user_id=user_id, public=public, content=content)
        with self._sessions.begin() as session:
            session.add(memory)
        return memory

    def update_memory(self, line_id: int, user_id: int, public: bool, content: str) -> bool:
        """
        Replaces one memory line's text. Only finds the line if it belongs to
        this user and this kind of memory (public or private), so the model
        can't edit someone else's lines, or private ones from a server
        channel, by guessing an ID. Returns False if nothing matched.
        """
        with self._sessions.begin() as session:
            memory = self._own_memory(session, line_id, user_id, public)
            if memory is None:
                return False
            # Set on the object (not with an UPDATE statement), so validation
            # on Memory.content and updated_at both still apply
            memory.content = content
            return True

    def delete_memory(self, line_id: int, user_id: int, public: bool) -> bool:
        """Deletes one memory line, with the same ownership check as update_memory."""
        with self._sessions.begin() as session:
            memory = self._own_memory(session, line_id, user_id, public)
            if memory is None:
                return False
            session.delete(memory)
            return True

    @staticmethod
    def _own_memory(session, line_id: int, user_id: int, public: bool) -> Memory | None:
        return session.scalar(
            select(Memory).where(
                Memory.id == line_id, Memory.user_id == user_id, Memory.public == public
            )
        )

    # --- Accounts ------------------------------------------------------------

    def cash_entries(self, user_id: int) -> list[Cash]:
        """Every deposit and withdrawal the user has made, oldest first."""
        with self._sessions() as session:
            return list(session.scalars(
                select(Cash).where(Cash.user_id == user_id).order_by(Cash.cash_id)
            ))

    def cash_put_in(self, user_id: int) -> int:
        """
        The money the user has put in, in cents: starting cash and deposits,
        minus withdrawals. 0 if they have no entries.
        """
        with self._sessions() as session:
            return session.scalar(
                select(func.coalesce(func.sum(Cash.amount_cents), 0))
                .where(Cash.user_id == user_id)
            )

    def cash_balance(self, user_id: int) -> int:
        """
        The cash the user has on hand, in cents: what they've put in, minus
        what their trades cost (a sale's negative quantity adds its money back).
        """
        with self._sessions() as session:
            trades_cost = session.scalar(
                select(func.coalesce(
                    func.sum(Ledger.share_quantity * Ledger.share_price_cents), 0
                )).where(Ledger.user_id == user_id)
            )
        # Fractional shares make the cost a float; money is kept in whole cents
        return self.cash_put_in(user_id) - round(trades_cost)

    def get_stock_ledger_by_user(self, user_id: int) -> list[Ledger]:
        """All of the user's trades, oldest first."""
        with self._sessions() as session:
            return list(session.scalars(
                select(Ledger).where(Ledger.user_id == user_id).order_by(Ledger.transaction_id)
            ))

    def get_ticker_by_id(self, ticker_id: int) -> Ticker | None:
        """The ticker with the given ID, or None if it doesn't exist."""
        with self._sessions() as session:
            return session.get(Ticker, ticker_id)

    def get_ticker_by_symbol(self, ticker: str) -> Ticker | None:
        """The ticker with the given symbol (any case), or None if it doesn't exist."""
        with self._sessions() as session:
            return session.scalar(select(Ticker).where(Ticker.ticker == ticker.upper()))
