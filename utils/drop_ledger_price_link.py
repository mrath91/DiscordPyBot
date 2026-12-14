"""
One-off migration: removes ledger.price_history_id (trades no longer link to
price_history) and empties price_history, so it only holds daily closes from
now on. Every trade, cash entry, message and memory is kept.

Stop the bot first, then run it once from the project folder:

    python -m utils.drop_ledger_price_link

It backs the database up to data/bot.backup-<time>.db before changing
anything, does everything in one transaction (all or nothing), and is safe to
run again: once the column is gone it only reports that and stops.

SQLite can't drop a column that's part of a foreign key, so the ledger table
is rebuilt: a new one is created from the current Ledger model, every row is
copied across with its transaction_id, and the old one is dropped.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime

from sqlalchemy.dialects import sqlite as sqlite_dialect
from sqlalchemy.schema import CreateIndex, CreateTable

import config
from db.data_models import Ledger


def main() -> None:
    path = config.DATABASE_PATH
    db = sqlite3.connect(path, isolation_level=None)    # transactions are managed below
    try:
        columns = [row[1] for row in db.execute("PRAGMA table_info(ledger)")]
        if not columns:
            print("No ledger table: nothing to do.")
            return
        if "price_history_id" not in columns:
            print("ledger.price_history_id is already gone: nothing to do.")
            return

        # A full copy first. The backup API includes anything still in the
        # -wal file, which copying bot.db by hand would miss.
        backup_path = path.with_name(f"bot.backup-{datetime.now():%Y%m%d-%H%M%S}.db")
        with sqlite3.connect(backup_path) as backup:
            db.backup(backup)
        print(f"Backed up to {backup_path}")

        trades = db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0]
        prices = db.execute("SELECT COUNT(*) FROM price_history").fetchone()[0]

        # Must be set outside a transaction. Off while the table is swapped,
        # so dropping the old ledger isn't blocked by its own foreign keys.
        db.execute("PRAGMA foreign_keys = OFF")
        db.execute("BEGIN")
        try:
            # Index names are shared across the database: the old ledger's must
            # go before the new ledger creates indexes with the same names
            old_indexes = [name for (name,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' "
                "AND tbl_name = 'ledger' AND sql IS NOT NULL"
            )]
            for name in old_indexes:
                db.execute(f'DROP INDEX "{name}"')
            db.execute("ALTER TABLE ledger RENAME TO ledger_old")

            # The new table exactly as the current model defines it
            dialect = sqlite_dialect.dialect()
            db.execute(str(CreateTable(Ledger.__table__).compile(dialect=dialect)))
            for index in Ledger.__table__.indexes:
                db.execute(str(CreateIndex(index).compile(dialect=dialect)))

            # Every column the new table has, copied with the same values
            keep = ", ".join(f'"{c.name}"' for c in Ledger.__table__.columns)
            db.execute(f"INSERT INTO ledger ({keep}) SELECT {keep} FROM ledger_old")
            copied = db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0]
            if copied != trades:
                raise RuntimeError(f"copied {copied} trades but there were {trades}")
            db.execute("DROP TABLE ledger_old")

            # Nothing points at price_history any more, so it can be emptied
            db.execute("DELETE FROM price_history")

            problems = db.execute("PRAGMA foreign_key_check").fetchall()
            if problems:
                raise RuntimeError(f"foreign key problems after the rebuild: {problems}")
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        finally:
            db.execute("PRAGMA foreign_keys = ON")

        print(f"Rebuilt ledger without price_history_id: {copied} trades kept.")
        print(f"Emptied price_history: {prices} old rows removed.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
