"""
Loading the models' instructions from prompts/.

A prompt can pull in a shared file with a line of its own:

    <<include shared/fact_scope.md>>

so rules several prompts share (like what counts as a fact worth
remembering) are written once. Paths are relative to the prompts folder.
Shared files mustn't contain { or }: general_chat.md is filled in with
str.format, which would read them as placeholders.
"""
from __future__ import annotations

import re
from pathlib import Path

_INCLUDE = re.compile(r"^<<include (?P<path>[^>]+)>>[ \t]*$", re.MULTILINE)


def load_prompt(prompt_dir: Path, name: str) -> str:
    """The prompt prompt_dir/name, with every include line replaced by that file's text."""
    text = (prompt_dir / name).read_text(encoding="utf-8")

    def include(match: re.Match) -> str:
        # Fails at startup, not mid-conversation, if a shared file is missing
        return (prompt_dir / match["path"].strip()).read_text(encoding="utf-8").strip()

    return _INCLUDE.sub(include, text)
