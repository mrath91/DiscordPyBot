"""
Tools the chat model can call to keep memory about the person it's talking to.

Built fresh for every reply, bound to that reply's user and to public or
private memory. The model only ever supplies the text and line ids, never
whose memory it is, so it can't write to anyone else's.
"""
from __future__ import annotations

from db.store import Store

# Longest memory line the model may save: one fact, not a summary
MAX_LINE_LENGTH = 300

# The two arguments the tools take, as JSON Schema
_CONTENT = {
    "type": "string",
    "description": "The fact, as one short line, e.g. 'Works night shifts as a nurse'.",
}
_LINE_ID = {
    "type": "integer",
    "description": "The number in [brackets] before the line, in what you remember.",
}


def _tool(name: str, description: str, **parameters: dict) -> dict:
    """One tool definition. Every parameter given is required."""
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": parameters,
                "required": list(parameters),
            },
        },
    }


def _content(arguments: dict) -> str:
    """The content argument, checked. Raises ValueError with a message for the model."""
    content = str(arguments.get("content") or "").strip()
    if not content:
        raise ValueError("content is missing or empty.")
    if len(content) > MAX_LINE_LENGTH:
        raise ValueError(
            f"content is {len(content)} characters; keep it to one fact, "
            f"under {MAX_LINE_LENGTH}."
        )
    return content


def _line_id(arguments: dict) -> int:
    """
    The line_id argument as an int. Small models often send it as a string
    ("7", or even "[7]"), so those are accepted too.
    """
    raw = str(arguments.get("line_id", "")).strip().strip("[]")
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"line_id must be a line number, got {arguments.get('line_id')!r}.") from None


class MemoryTools:
    """
    Memory tools for one reply. Fits LLMService's Tools protocol
    (ollama_tools + call), like MCPService does.
    """

    def __init__(self, store: Store, user_id: int, public: bool) -> None:
        self.store = store
        self.user_id = user_id      # whose memory: the person being answered
        self.public = public        # False in DMs: private memory, only used in DMs

    def ollama_tools(self) -> list[dict]:
        """The three tools, in the format Ollama's chat(tools=...) expects."""
        # The model decides when to call a tool from its description alone
        return [
            _tool(
                "remember",
                "Save one lasting fact about the person you're replying to, "
                "e.g. their job, a preference or something they're working on. "
                "Not small talk. If a line about it already exists, use "
                "update_memory instead.",
                content=_CONTENT,
            ),
            _tool(
                "update_memory",
                "Rewrite one line of what you remember about the person you're "
                "replying to: to add new details about the same topic, when it "
                "has changed or was wrong, or to merge an overlapping line into "
                "it. The new content replaces the whole line, so keep what's "
                "still true.",
                line_id=_LINE_ID,
                content=_CONTENT,
            ),
            _tool(
                "forget",
                "Delete one line of what you remember about the person you're "
                "replying to: when it's no longer true and there's nothing to "
                "replace it with, when it duplicates another line, or when they "
                "ask you to forget it.",
                line_id=_LINE_ID,
            ),
        ]

    async def call(self, name: str, arguments: dict) -> str:
        """
        Runs a tool and returns its result as text. Anything wrong with the
        call comes back as text too, so the model can correct itself.
        """
        try:
            if name == "remember":
                return self.remember(_content(arguments))
            if name == "update_memory":
                return self.update_memory(_line_id(arguments), _content(arguments))
            if name == "forget":
                return self.forget(_line_id(arguments))
        except ValueError as e:
            return f"Error: {e}"
        return f"Error: there's no memory tool called '{name}'."

    def remember(self, content: str) -> str:
        memory = self.store.add_memory(self.user_id, self.public, content)
        lines = self.store.memory_lines(self.user_id, self.public)
        listing = "\n".join(f"[{line.id}] {line.content}" for line in lines)
        return (
            f"Saved as line {memory.id}. Their memory now:\n{listing}\n"
            "If the new line is about the same thing as another line, merge them now: "
            "update_memory one with the combined fact, then forget the other."
        )

    def update_memory(self, line_id: int, content: str) -> str:
        if self.store.update_memory(line_id, self.user_id, self.public, content):
            return f"Updated line {line_id}."
        return f"There's no line {line_id} in this person's memory."

    def forget(self, line_id: int) -> str:
        if self.store.delete_memory(line_id, self.user_id, self.public):
            return f"Deleted line {line_id}."
        return f"There's no line {line_id} in this person's memory."
