"""
The database table models. Importing this package imports every model, which
SQLAlchemy needs before the first query: relationships name each other by
string (e.g. "Msg.author_id"), and those are only found once both are loaded.
"""
from db.db_classes.base import Base
from db.db_classes.channel import Channel
from db.db_classes.memory import Memory
from db.db_classes.msg import Msg
from db.db_classes.user import User

__all__ = ["Base", "Channel", "Memory", "Msg", "User"]
