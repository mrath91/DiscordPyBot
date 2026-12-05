import os
from pathlib import Path


def write_atomic(path: Path, text: str) -> None:
    """
    Writes text to a file all-or-nothing: it goes to a temporary file first,
    which then replaces the real one. If the bot is killed mid-write, the old
    file is left intact instead of half-written (which would break loading).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
