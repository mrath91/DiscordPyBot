from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from models.channel import Channel
from models.user import User


class FileService:
    """
    The only code that reads or writes files. Models turn themselves into
    plain dicts and text (to_dict / from_dict); this decides where those go.

    Layout:
        <user_dir>/<user id>/profile.json   names and aliases
        <user_dir>/<user id>/memory.md      public memory
        <user_dir>/<user id>/private.md     private memory (from DMs)
        <channel_dir>/<channel id>.json     channel and its history

    Every write is atomic: a crash mid-save leaves the old file, never a
    half-written one.
    """

    def __init__(self, user_dir: Path, channel_dir: Path) -> None:
        self.user_dir = Path(user_dir)
        self.channel_dir = Path(channel_dir)

    # --- Where things live ---------------------------------------------------

    def _user_folder(self, user_id: str) -> Path:
        return self.user_dir / user_id

    def _channel_file(self, channel_id: str) -> Path:
        return self.channel_dir / f"{channel_id}.json"

    # --- Users ---------------------------------------------------------------

    def save_user(self, user: User) -> None:
        folder = self._user_folder(user.user_id)
        self.write_json(folder / "profile.json", user.to_dict())
        self.write_text(folder / "memory.md", user.public_memory)
        self.write_text(folder / "private.md", user.private_memory)

    def load_users(self) -> dict[str, User]:
        """Every saved user, keyed by ID. A user with no memory files yet has empty memory."""
        users: dict[str, User] = {}
        if not self.user_dir.exists():
            return users
        for folder in self.user_dir.iterdir():
            profile = self.read_json(folder / "profile.json")
            if profile is None:
                continue
            user = User.from_dict(
                profile,
                public_memory=self.read_text(folder / "memory.md"),
                private_memory=self.read_text(folder / "private.md"),
            )
            users[user.user_id] = user
        return users

    # --- Channels ------------------------------------------------------------

    def save_channel(self, channel: Channel) -> None:
        self.write_json(self._channel_file(channel.channel_id), channel.to_dict())

    def load_channels(self) -> dict[str, Channel]:
        """Every saved channel, keyed by ID."""
        channels: dict[str, Channel] = {}
        if not self.channel_dir.exists():
            return channels
        for path in self.channel_dir.glob("*.json"):
            data = self.read_json(path)
            if data is None:
                continue
            channel = Channel.from_dict(data)
            channels[channel.channel_id] = channel
        return channels

    # --- File types ----------------------------------------------------------
    # One atomic write underneath; each type only decides how to turn its
    # data into text. Add a new type by adding a read_x / write_x pair.

    def write_text(self, path: Path, content: str) -> None:
        self._atomic_write(path, content)

    def read_text(self, path: Path, default: str = "") -> str:
        """The file's text, or default if it doesn't exist."""
        try:
            return path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return default

    def write_json(self, path: Path, data: dict) -> None:
        self._atomic_write(path, json.dumps(data, ensure_ascii=False, indent=4))

    def read_json(self, path: Path) -> dict | None:
        """
        The file's contents, or None if it doesn't exist or isn't valid JSON.
        A broken file is reported and skipped, so one bad file can't stop the
        bot from starting.
        """
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None
        except json.JSONDecodeError as e:
            print(f"Skipping unreadable file {path}: {e}")
            return None

    def _atomic_write(self, path: Path, content: str) -> None:
        """
        Writes to a temporary file in the same folder, then swaps it into
        place. os.replace is all-or-nothing, so readers (and the next start)
        see either the old file or the new one.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())  # make sure it's on disk before the swap
            os.replace(tmp_path, path)
        except BaseException:
            os.unlink(tmp_path)
            raise
