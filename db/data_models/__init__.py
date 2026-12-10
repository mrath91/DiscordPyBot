"""
The database table models. Importing this package imports every model, which
SQLAlchemy needs before the first query: relationships name each other by
string (e.g. "Msg.author_id"), and those are only found once both are loaded.
"""
from db.data_models.base import Base
from db.data_models.chat_models.channel import Channel
from db.data_models.memory_models.extraction_cursor import ExtractionCursor
from db.data_models.memory_models.memory import Memory
from db.data_models.chat_models.msg import Msg
from db.data_models.chat_models.user import User
from db.data_models.account_models.ticker import Ticker
from db.data_models.account_models.ledger import Ledger
from db.data_models.account_models.price_history import PriceHistory
from db.data_models.account_models.cash import Cash

__all__ = ["Base", "Channel", "ExtractionCursor", "Memory", "Msg", "User", "Ticker", "Ledger", "PriceHistory", "Cash"]
