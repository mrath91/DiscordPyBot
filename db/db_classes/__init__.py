"""
The database table models. Importing this package imports every model, which
SQLAlchemy needs before the first query: relationships name each other by
string (e.g. "Msg.author_id"), and those are only found once both are loaded.
"""
from db.db_classes.base import Base
from db.db_classes.channel import Channel
from db.db_classes.extraction_cursor import ExtractionCursor
from db.db_classes.memory import Memory
from db.db_classes.msg import Msg
from db.db_classes.user import User
from db.db_classes.ticker import Ticker
from db.db_classes.ledger import Ledger
from db.db_classes.price_history import PriceHistory
from db.db_classes.cash import Cash

__all__ = ["Base", "Channel", "ExtractionCursor", "Memory", "Msg", "User", "Ticker", "Ledger", "PriceHistory", "Cash"]
