"""
Skills: extra instructions the chat model only gets when a message needs
them, so the base prompt stays short. Each is a markdown file in skills/,
with a small header saying when it applies:

    ---
    name: portfolio
    description: What it's for (for people reading the file, and the logs)
    triggers: buy, sell, account      (whole words, any case)
    pattern: \\$[A-Za-z]{1,5}\\b      (optional: a regular expression)
    ---
    # The instructions themselves...

The bot, not the model, decides which skills apply (see matches): a small
model asked to load a skill itself would sometimes skip it.
The instructions are filled in with str.format like general_chat.md, so
they can use its placeholders (e.g. {starting_cash}) and mustn't contain
other { or }.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Skill:
    name: str
    description: str
    instructions: str
    trigger: re.Pattern     # matches any of its trigger words, or its pattern

    def matches(self, text: str) -> bool:
        return self.trigger.search(text) is not None


def load_skills(skill_dir: Path) -> list[Skill]:
    """Every skill in skill_dir, sorted by name. None if the folder doesn't exist."""
    if not skill_dir.is_dir():
        return []
    return [_load_skill(path) for path in sorted(skill_dir.glob("*.md"))]


def _load_skill(path: Path) -> Skill:
    text = path.read_text(encoding="utf-8")
    header, instructions = _split_header(text, path)
    triggers = [t.strip() for t in header.get("triggers", "").split(",") if t.strip()]
    alternatives = [rf"\b{re.escape(t)}\b" for t in triggers]
    if header.get("pattern"):
        alternatives.append(header["pattern"])
    if not alternatives:
        raise ValueError(f"{path}: a skill needs triggers or a pattern, or it never applies")
    return Skill(
        name=header.get("name") or path.stem,
        description=header.get("description", ""),
        instructions=instructions.strip(),
        trigger=re.compile("|".join(alternatives), re.IGNORECASE),
    )


def _split_header(text: str, path: Path) -> tuple[dict[str, str], str]:
    """The "key: value" lines between the opening --- lines, and the text after them."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError(f"{path}: a skill must start with a --- header")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise ValueError(f"{path}: the header's closing --- is missing") from None
    header = {}
    for line in lines[1:end]:
        key, colon, value = line.partition(":")
        if colon:
            header[key.strip().lower()] = value.strip()
    return header, "\n".join(lines[end + 1:])
