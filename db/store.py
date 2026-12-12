"""
All reading and writing of the database. The only file that uses sessions:
the rest of the bot calls Store's methods and gets plain model objects back.

    engine = create_db_engine(config.DATA_DIR / "bot.db")
    store = Store(engine)
    user = store.get_or_create_user(1234, "alice", "Alice")
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, UTC
from pathlib import Path

from sqlalchemy import Engine, create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from db.data_models import Base, Cash, Channel, ExtractionCursor, Ledger, Memory, Msg, Ticker, User, Cash, PriceHistory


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
    ask Store for related rows instead (e.g. get_memory(user_id, public),
    not user.memories).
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

    # --- Memory extraction ---------------------------------------------------
    # Each channel has a cursor: the last message already read for facts.
    # A channel with no cursor yet has had nothing read.

    def count_unextracted(self, channel_id: int) -> int:
        """How many messages from people (not the bot) haven't been read for facts yet."""
        with self._sessions() as session:
            after = self._cursor_position(session, channel_id)
            return session.scalar(
                select(func.count()).select_from(Msg).where(
                    Msg.channel_id == channel_id,
                    Msg.discord_id > after,
                    Msg.from_bot.is_(False),
                )
            )

    def unextracted_messages(self, channel_id: int, limit: int) -> list[Msg]:
        """
        The oldest `limit` messages not yet read for facts, the bot's included,
        oldest first (transcript order).
        """
        with self._sessions() as session:
            after = self._cursor_position(session, channel_id)
            return list(session.scalars(
                select(Msg)
                .where(Msg.channel_id == channel_id, Msg.discord_id > after)
                .order_by(Msg.discord_id)
                .limit(limit)
            ))

    def set_extraction_cursor(self, channel_id: int, last_message_id: int) -> None:
        """Marks every message up to last_message_id as read. Never moves the cursor back."""
        with self._sessions.begin() as session:
            cursor = session.get(ExtractionCursor, channel_id)
            if cursor is None:
                session.add(ExtractionCursor(channel_id=channel_id, last_message_id=last_message_id))
            elif last_message_id > cursor.last_message_id:
                cursor.last_message_id = last_message_id

    @staticmethod
    def _cursor_position(session, channel_id: int) -> int:
        """The last message read in the channel, or 0 if none has been."""
        cursor = session.get(ExtractionCursor, channel_id)
        return cursor.last_message_id if cursor is not None else 0

    # --- Memory --------------------------------------------------------------

    def get_memory(self, user_id: int, public: bool) -> Memory | None:
        """The user's public or private memory, or None if nothing's been saved yet."""
        with self._sessions() as session:
            return self._memory_row(session, user_id, public)

    def append_memory_fact(self, user_id: int, public: bool, fact: str) -> int:
        """
        Adds one fact to the end of the user's memory, as a "- " bullet, and
        creates their memory the first time. Returns how many facts have been
        appended since the last rewrite, this one included.
        """
        with self._sessions.begin() as session:
            memory = self._memory_row(session, user_id, public)
            if memory is None:
                memory = Memory(user_id=user_id, public=public, content="", new_facts=0)
                session.add(memory)
            separator = "\n" if memory.content else ""
            memory.content = f"{memory.content}{separator}- {fact}"
            memory.new_facts += 1
            return memory.new_facts

    def replace_memory(self, user_id: int, public: bool, rewritten_from: str, summary: str) -> None:
        """
        Swaps in a rewritten summary of rewritten_from, the content as it was
        when the rewrite started.

        Facts can be appended while the model is rewriting. Appends only ever
        add to the end, so whatever follows rewritten_from now is those facts:
        they're kept below the new summary, and still count as new.
        """
        with self._sessions.begin() as session:
            memory = self._memory_row(session, user_id, public)
            if memory is None or not memory.content.startswith(rewritten_from):
                # Changed some other way in the meantime: keep it, try again later
                return
            appended = memory.content[len(rewritten_from):].strip("\n")
            memory.content = "\n".join(part for part in (summary.strip(), appended) if part)
            memory.new_facts = len(appended.splitlines())

    def clean_all_memories(self, clean: Callable[[str], str]) -> list[tuple[int, bool, int]]:
        """
        Runs clean over every memory and saves whatever it changes, in one
        transaction. Returns (user_id, public, lines removed) for each memory
        that changed. new_facts is capped at the lines left, so a rewrite isn't
        owed for facts that are gone.
        """
        changed = []
        with self._sessions.begin() as session:
            for memory in session.scalars(select(Memory)):
                cleaned = clean(memory.content)
                if cleaned == memory.content:
                    continue
                removed = len(memory.content.splitlines()) - len(cleaned.splitlines())
                memory.content = cleaned
                memory.new_facts = min(memory.new_facts, len(cleaned.splitlines()))
                changed.append((memory.user_id, memory.public, removed))
        return changed

    @staticmethod
    def _memory_row(session, user_id: int, public: bool) -> Memory | None:
        return session.scalar(
            select(Memory).where(Memory.user_id == user_id, Memory.public == public)
        )

    # --- Accounts ------------------------------------------------------------

    # def cash_entries(self, user_id: int) -> list[Cash]:
    #     """Every deposit and withdrawal the user has made, oldest first."""
    #     with self._sessions() as session:
    #         return list(session.scalars(
    #             select(Cash).where(Cash.user_id == user_id).order_by(Cash.cash_id)
    #         ))

    # def cash_put_in(self, user_id: int) -> int:
    #     """
    #     The money the user has put in, in cents: starting cash and deposits,
    #     minus withdrawals. 0 if they have no entries.
    #     """
    #     with self._sessions() as session:
    #         return session.scalar(
    #             select(func.coalesce(func.sum(Cash.amount_cents), 0))
    #             .where(Cash.user_id == user_id)
    #         )

    # def cash_balance(self, user_id: int) -> int:
    #     """
    #     The cash the user has on hand, in cents: what they've put in, minus
    #     what their trades cost (a sale's negative quantity adds its money back).
    #     """
    #     with self._sessions() as session:
    #         trades_cost = session.scalar(
    #             select(func.coalesce(
    #                 func.sum(Ledger.share_quantity * Ledger.share_price_cents), 0
    #             )).where(Ledger.user_id == user_id)
    #         )
    #     # Fractional shares make the cost a float; money is kept in whole cents
    #     return self.cash_put_in(user_id) - round(trades_cost)

    # def get_stock_ledger_by_user(self, user_id: int) -> list[Ledger]:
    #     """All of the user's trades, oldest first."""
    #     with self._sessions() as session:
    #         return list(session.scalars(
    #             select(Ledger).where(Ledger.user_id == user_id).order_by(Ledger.transaction_id)
    #         ))

    # def get_ticker_by_id(self, ticker_id: int) -> Ticker | None:
    #     """The ticker with the given ID, or None if it doesn't exist."""
    #     with self._sessions() as session:
    #         return session.get(Ticker, ticker_id)

    # def get_ticker_by_symbol(self, ticker: str) -> Ticker | None:
    #     """The ticker with the given symbol (any case), or None if it doesn't exist."""
    #     with self._sessions() as session:
    #         return session.scalar(select(Ticker).where(Ticker.ticker == ticker.upper()))

    def add_cash(self, user_id: int, amount_cents: int, note: str | None = None, timestamp: datetime | None = None) -> int:
        """
        Add cash to the user's account and return the cash ID.
        """
        with self._sessions() as session:
            if timestamp is None:
                timestamp = datetime.now(UTC)
            cash = Cash(user_id=user_id, amount_cents=amount_cents, note=note, transaction_date=timestamp)
            session.add(cash)
            session.commit()
            return cash.cash_id
    
    def deduct_cash(self, user_id: int, amount_cents: int, note: str | None = None, timestamp: datetime | None = None) -> None:
        """
        Deduct cash from the user's account.
        """
        self.add_cash(user_id, -amount_cents, note=note, timestamp=timestamp)

    def cash_balance(self, user_id: int) -> int:
        """
        The cash the user has on hand, in cents: the sum of their cash entries.
        Every trade's cost or proceeds is a cash entry (see record_trade), so
        trades must not be counted again here. 0 if they have no entries.
        """
        with self._sessions() as session:
            return session.scalar(
                select(func.coalesce(func.sum(Cash.amount_cents), 0))
                .where(Cash.user_id == user_id)
            )

    def record_trade(
        self,
        user_id: int,
        ticker_id: int,
        share_quantity: float,
        share_price_cents: int,
        cash_cents: int,
        price_history_id: int | None = None,
        timestamp: datetime | None = None,
        note: str | None = None,
    ) -> int:
        """
        Records a trade in one transaction: the ledger entry and the cash it
        moved. Either both are saved or neither is.

        share_quantity is positive for buys (including covering a short) and
        negative for sells (including shorting). cash_cents is the cash
        change: negative when money is paid, positive when it's received.
        Returns the ledger entry's transaction ID.
        """
        if timestamp is None:
            timestamp = datetime.now(UTC)
        with self._sessions.begin() as session:
            session.add(Cash(
                user_id=user_id, amount_cents=cash_cents, note=note, transaction_date=timestamp
            ))
            ledger = Ledger(
                user_id=user_id,
                ticker_id=ticker_id,
                share_quantity=share_quantity,
                share_price_cents=share_price_cents,
                price_history_id=price_history_id,
                transaction_date=timestamp,
            )
            session.add(ledger)
            session.flush()     # assigns transaction_id before the commit
            return ledger.transaction_id

    def get_trades(self, user_id: int) -> list[tuple[str, float, int]]:
        """
        Every trade the user has made, oldest first: (symbol, share quantity,
        price per share in cents). Quantities are signed like the ledger's.
        Replaying them in order gives each position and its average cost.
        """
        with self._sessions() as session:
            return [
                (symbol, quantity, price)
                for symbol, quantity, price in session.execute(
                    select(Ticker.ticker, Ledger.share_quantity, Ledger.share_price_cents)
                    .join(Ticker, Ledger.ticker_id == Ticker.ticker_id)
                    .where(Ledger.user_id == user_id)
                    .order_by(Ledger.transaction_id)
                )
            ]

    def get_cash(self, user_id: int) -> list[Cash]:
        """All of the user's cash entries, oldest first."""
        with self._sessions() as session:
            return list(session.scalars(
                select(Cash).where(Cash.user_id == user_id).order_by(Cash.transaction_date)
            ))

    def add_ledger_entry(self, user_id: int, ticker_id: int, share_quantity: float, share_price_cents: int, price_history_id: int | None = None, transaction_date: datetime | None = None) -> int:
        """
        Add a ledger entry for the user and return the transaction ID.
        """
        with self._sessions() as session:
            if transaction_date is None:
                transaction_date = datetime.now(UTC)
            ledger = Ledger(
                user_id=user_id,
                ticker_id=ticker_id,
                share_quantity=share_quantity,
                share_price_cents=share_price_cents,
                price_history_id=price_history_id,
                transaction_date=transaction_date
            )
            session.add(ledger)
            session.commit()
            return ledger.transaction_id

    def add_price_history(self, ticker_id: int, price_cents: int, timestamp: datetime | None = None) -> int:
        """
        Add a price history entry for the ticker and return the row ID.
        """
        with self._sessions() as session:
            if timestamp is None:
                timestamp = datetime.now(UTC)
            price_history = PriceHistory(
                ticker_id=ticker_id,
                price_cents=price_cents,
                timestamp=timestamp
            )
            session.add(price_history)
            session.commit()
            return price_history.row_id

    def get_or_create_ticker(self, symbol: str) -> int:
        """
        Get a ticker by its symbol, or create it if it doesn't exist.
        Returns the ticker ID.
        """
        with self._sessions() as session:
            ticker = session.scalar(
                select(Ticker).where(Ticker.ticker == symbol.upper())
            )
            if ticker is None:
                ticker = Ticker(ticker=symbol.upper())
                session.add(ticker)
                session.commit()
            return ticker.ticker_id

    def get_ticker(self, symbol: str) -> Ticker | None:
        """Get a ticker by its symbol, or None if it doesn't exist."""
        with self._sessions() as session:
            return session.scalar(
                select(Ticker).where(Ticker.ticker == symbol.upper())
            )      
