"""
All reading and writing of the database. The only file that uses sessions:
the rest of the bot calls Store's methods and gets plain model objects back.

    engine = create_db_engine(config.DATA_DIR / "bot.db")
    store = Store(engine)
    user = store.get_or_create_user(1234, "alice", "Alice")
"""
from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime, UTC
from pathlib import Path

from sqlalchemy import Engine, create_engine, event, exists, func, inspect, select, text
from sqlalchemy.orm import sessionmaker

from db.data_models import Base, Cash, Channel, ExtractionCursor, Ledger, Memory, Msg, PriceHistory, Ticker, User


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
        # Lets another process (e.g. a script in utils/) read while the bot writes
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    # Only creates missing tables: it never changes a table that already exists
    Base.metadata.create_all(engine)
    _add_missing_columns(engine)
    _create_message_search(engine)
    return engine


def _add_missing_columns(engine: Engine) -> None:
    """
    Adds columns that were added to the models after a database was created,
    since create_all leaves existing tables as they are.
    """
    columns = {c["name"] for c in inspect(engine).get_columns("messages")}
    if "exclude_from_memory" not in columns:
        with engine.begin() as connection:
            # NOT NULL DEFAULT 0, so existing messages read back as False, not None
            connection.execute(text(
                "ALTER TABLE messages ADD COLUMN exclude_from_memory BOOLEAN NOT NULL DEFAULT 0"
            ))


# Full-text search over messages, for BM25-ranked search (FTS5's bm25()).
#
# messages_fts is an index, not a table the bot writes to: the triggers keep it
# in step with messages, so code only ever writes messages. Each row's rowid is
# its message's discord_id, so a search joins back with
# messages.discord_id = messages_fts.rowid for the author, channel and flags.
#
# It keeps its own copy of the text rather than reading it from messages
# (FTS5's "external content" mode): that mode needs messages' rowid to be
# discord_id, and it isn't (the column is BIGINT, not INTEGER PRIMARY KEY), so
# VACUUM could renumber it and quietly break the index. Messages are short, so
# the copy costs little.
#
# The porter tokenizer matches word forms ("trade", "trades", "trading"), and
# remove_diacritics makes "café" match "cafe".
#
# Not an ORM model: create_all can't create virtual tables, and nothing should
# write to it directly. To remove it, drop the table and the three triggers.
_MESSAGE_SEARCH_DDL = (
    """
    CREATE VIRTUAL TABLE messages_fts USING fts5(
        content,
        tokenize = 'porter unicode61 remove_diacritics 2'
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS messages_fts_insert AFTER INSERT ON messages BEGIN
        INSERT INTO messages_fts (rowid, content) VALUES (new.discord_id, new.content);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS messages_fts_delete AFTER DELETE ON messages BEGIN
        DELETE FROM messages_fts WHERE rowid = old.discord_id;
    END
    """,
    # Only when the text changes: flag updates like exclude_from_memory don't
    # touch the index
    """
    CREATE TRIGGER IF NOT EXISTS messages_fts_update AFTER UPDATE OF content ON messages BEGIN
        DELETE FROM messages_fts WHERE rowid = old.discord_id;
        INSERT INTO messages_fts (rowid, content) VALUES (new.discord_id, new.content);
    END
    """,
    # Messages saved before the index existed
    "INSERT INTO messages_fts (rowid, content) SELECT discord_id, content FROM messages",
)


def _create_message_search(engine: Engine) -> None:
    """
    Creates messages_fts and the triggers that keep it up to date, and indexes
    the messages already saved, if the database doesn't have it yet. All in one
    transaction: if any step fails, none of it is kept, and it's tried again on
    the next start.
    """
    if inspect(engine).has_table("messages_fts"):
        return
    with engine.begin() as connection:
        for statement in _MESSAGE_SEARCH_DDL:
            connection.execute(text(statement))


# Store.search_messages: the best matches in messages_fts, joined back to
# messages for the filters. bm25() is lower for a better match, so ascending
# order puts the best first. MATCH has to name the table itself, not an alias.
_SEARCH_MESSAGES = text("""
    SELECT messages.* FROM messages_fts
    JOIN messages ON messages.discord_id = messages_fts.rowid
    WHERE messages_fts MATCH :match
      AND messages.channel_id = :channel_id
      AND messages.discord_id < :before
      AND NOT messages.exclude_from_memory
    ORDER BY bm25(messages_fts)
    LIMIT :limit
""")


def _match_expression(query: str) -> str:
    """
    query as an FTS5 search for any of its words, e.g. 'tacos on friday?' ->
    '"tacos" OR "on" OR "friday"'. Each word is quoted, so quotes, -, :, *, AND
    and the like in query are searched for as text, never read as FTS5 syntax
    (which would fail or search for the wrong thing). OR, not FTS5's default
    AND, so a message needn't have every word: BM25 ranks the ones with more,
    and rarer, words first. "" if query has no words.
    """
    return " OR ".join(f'"{word}"' for word in re.findall(r"\w+", query))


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
        exclude_from_memory: bool = False,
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
            exclude_from_memory=exclude_from_memory,
        )
        if sent_at is not None:
            msg.sent_at = sent_at
        with self._sessions.begin() as session:
            session.add(msg)
        return msg

    def mem_exclude_true(self, discord_id: int) -> None:
        """Marks a saved message for memory extraction to skip. No-op if it doesn't exist."""
        with self._sessions.begin() as session:
            msg = session.get(Msg, discord_id)
            if msg is not None:
                msg.exclude_from_memory = True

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

    def search_messages(
        self, channel_id: int, query: str, limit: int, before: int | None = None
    ) -> list[Msg]:
        """
        The `limit` messages in the channel that best match query, ranked by
        BM25 (see messages_fts), then returned oldest first. A message matches
        if it has any of query's words, in any form ("trading" finds "trade");
        ones with more of the words, and rarer ones, rank higher.

        With before (a message's discord_id), only messages sent before it are
        searched: pass the message being answered, or it finds itself.
        Messages marked exclude_from_memory are never returned.
        """
        match = _match_expression(query)
        if not match:
            return []
        with self._sessions() as session:
            best_first = session.scalars(
                select(Msg).from_statement(_SEARCH_MESSAGES),
                {
                    "match": match,
                    "channel_id": channel_id,
                    # Discord IDs are positive, so 2**63 - 1 means "no limit"
                    "before": before if before is not None else 2**63 - 1,
                    "limit": limit,
                },
            ).all()
        return sorted(best_first, key=lambda msg: msg.discord_id)

    # --- Memory extraction ---------------------------------------------------
    # Each channel has a cursor: the last message already read for facts.
    # A channel with no cursor yet has had nothing read.

    def count_unextracted(self, channel_id: int) -> int:
        """
        How many messages from people (not the bot) haven't been read for facts
        yet, leaving out those excluded from memory.
        """
        with self._sessions() as session:
            after = self._cursor_position(session, channel_id)
            return session.scalar(
                select(func.count()).select_from(Msg).where(
                    Msg.channel_id == channel_id,
                    Msg.discord_id > after,
                    Msg.from_bot.is_(False),
                    Msg.exclude_from_memory.is_(False),
                )
            )

    def unextracted_messages(self, channel_id: int, limit: int) -> list[Msg]:
        """
        The oldest `limit` messages not yet read for facts, the bot's included,
        oldest first (transcript order). Messages excluded from memory are
        included too, so the cursor can move past them: callers drop them.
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

    def add_cash(self, user_id: int, amount_cents: int, note: str | None = None, timestamp: datetime | None = None) -> int:
        """
        Adds a cash entry (positive = money in, negative = money out) and
        returns its cash ID.
        """
        if timestamp is None:
            timestamp = datetime.now(UTC)
        with self._sessions.begin() as session:
            cash = Cash(user_id=user_id, amount_cents=amount_cents, note=note, transaction_date=timestamp)
            session.add(cash)
            session.flush()     # assigns cash_id before the commit
            return cash.cash_id

    def has_account(self, user_id: int) -> bool:
        """Whether the user has an account, i.e. at least one cash entry."""
        with self._sessions() as session:
            return session.scalar(select(exists().where(Cash.user_id == user_id)))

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

    def add_price_history(self, ticker_id: int, price_cents: int, timestamp: datetime | None = None) -> int:
        """Saves a price for the ticker and returns its row ID."""
        if timestamp is None:
            timestamp = datetime.now(UTC)
        with self._sessions.begin() as session:
            price_history = PriceHistory(ticker_id=ticker_id, price_cents=price_cents, timestamp=timestamp)
            session.add(price_history)
            session.flush()     # assigns row_id before the commit
            return price_history.row_id

    def last_closes(self, symbols: list[str], before: datetime) -> dict[str, int]:
        """
        Each symbol's latest saved price from before `before`, in cents.
        Symbols with no saved price are left out.
        """
        # SQLite keeps no timezone, and timestamps are saved in UTC
        before = before.astimezone(UTC).replace(tzinfo=None)
        closes = {}
        with self._sessions() as session:
            # One small query per symbol, each served by the (ticker_id, timestamp) index
            for symbol in symbols:
                price = session.scalar(
                    select(PriceHistory.price_cents)
                    .join(Ticker, PriceHistory.ticker_id == Ticker.ticker_id)
                    .where(Ticker.ticker == symbol.upper(), PriceHistory.timestamp < before)
                    .order_by(PriceHistory.timestamp.desc())
                    .limit(1)
                )
                if price is not None:
                    closes[symbol] = price
        return closes

    def get_or_create_ticker(self, symbol: str) -> int:
        """The ticker's ID for symbol, creating the ticker the first time it's seen."""
        with self._sessions.begin() as session:
            ticker = session.scalar(select(Ticker).where(Ticker.ticker == symbol.upper()))
            if ticker is None:
                ticker = Ticker(ticker=symbol.upper())
                session.add(ticker)
                session.flush()     # assigns ticker_id before the commit
            return ticker.ticker_id

    def get_all_tickers(self) -> list[Ticker]:
        """Every ticker ever traded."""
        with self._sessions() as session:
            return list(session.scalars(select(Ticker)))

    def account_user_ids(self) -> list[int]:
        """Every user with at least one cash entry, i.e. everyone with an account."""
        with self._sessions() as session:
            return list(session.scalars(
                select(Cash.user_id).distinct().order_by(Cash.user_id)
            ))
