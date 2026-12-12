"""
Removes trading-account data (trades, positions, cash, balances, gains and
losses) from everyone's saved memory. The bot no longer saves it, but lines
saved before that are still there. Run it once, from the project folder:

    python -m utils.scrub_account_memory

Safe to run while the bot is running, and safe to run again: it only removes
the lines services.memory_tools.is_account_fact recognizes.
"""
from __future__ import annotations

import config
from db.store import Store, create_db_engine
from services.memory_tools import strip_account_lines


def main() -> None:
    engine = create_db_engine(config.DATABASE_PATH)
    try:
        changed = Store(engine).clean_all_memories(strip_account_lines)
    finally:
        engine.dispose()
    for user_id, public, removed in changed:
        kind = "public" if public else "private"
        print(f"User {user_id} ({kind} memory): removed {removed} line(s)")
    print(f"Done: {len(changed)} memory/memories changed.")


if __name__ == "__main__":
    main()
