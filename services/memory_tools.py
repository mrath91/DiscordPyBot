"""
The tool the chat model calls to remember things about the person it's talking to.

Built fresh for every reply, bound to that reply's user and to public or
private memory. The model only ever supplies the fact, never whose memory it
is, so it can't write to anyone else's.

The model only adds facts. Merging them into the summary, fixing what has
changed and dropping what's stale is the rewrite's job (see
MessageService.rewrite_memory), which a small model does far more reliably
in one go than through many small edits.
"""
from __future__ import annotations
from datetime import datetime, UTC

from db.store import Store

# Longest fact the model may save: one fact, not a summary
MAX_FACT_LENGTH = 300

# The tools MemoryTools offers. They're built per reply, so this is how
# startup can list them before any reply exists.
TOOL_NAMES = ("remember", "add_cash")


def _fact(arguments: dict) -> str:
    """The fact argument, checked. Raises ValueError with a message for the model."""
    return clean_fact(str(arguments.get("fact") or ""))


def clean_fact(text: str) -> str:
    """
    One fact, ready to save as a "- " bullet: a leading bullet and any
    newlines are dropped. Raises ValueError if it's empty or too long.
    Shared by the remember tool and memory extraction, so both save facts
    the same way.
    """
    fact = " ".join(text.strip().lstrip("-*• ").split())
    if not fact:
        raise ValueError("fact is missing or empty.")
    if len(fact) > MAX_FACT_LENGTH:
        raise ValueError(
            f"fact is {len(fact)} characters; keep it to one fact, under {MAX_FACT_LENGTH}."
        )
    return fact


class MemoryTools:
    """
    The memory tool for one reply. Fits LLMService's Tools protocol
    (ollama_tools + call), like MCPService does.
    """

    def __init__(self, store: Store, user_id: int, public: bool) -> None:
        self.store = store
        self.user_id = user_id      # whose memory: the person being answered
        self.public = public        # False in DMs: private memory, only used in DMs

    def ollama_tools(self) -> list[dict]:
        """The remember tool, in the format Ollama's chat(tools=...) expects."""
        # The model decides when to call a tool from its description alone
        return [{
            "type": "function",
            "function": {
                "name": "remember",
                "description": (
                    "Save something new and lasting about the person you're replying "
                    "to: their job, a preference, someone in their life, a plan, or a "
                    "change to something you remember (e.g. 'Moved from Denver to "
                    "Austin'). Not small talk, and not what you already remember."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "fact": {
                            "type": "string",
                            "description": "One short, specific line, e.g. 'Works night shifts as a nurse'.",
                        },
                    },
                    "required": ["fact"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "add_cash",
                "description": "Add cash to the user's account.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "amount": {
                            "type": "integer",
                            "description": "The amount of cash to add, in dollars.",
                        },
                        "note": {
                            "type": "string",
                            "description": "An optional note for the cash entry.",
                        },
                        "timestamp": {
                            "type": "string",
                            "description": "An optional timestamp for the cash entry.",
                        },
                    },
                    "required": ["amount"],
                },
            },
        }]

    async def call(self, name: str, arguments: dict) -> str:
        """
        Runs the tool and returns its result as text. Anything wrong with the
        call comes back as text too, so the model can correct itself.
        """
        # Each tool checks only its own arguments. A missing or wrong argument
        # comes back as an error the model can read, never as an exception.
        try:
            if name == "remember":
                return self.remember(arguments)
            if name == "add_cash":
                return self.add_cash(arguments)
        except ValueError as e:
            return f"Error: {e}"
        return f"Error: there's no memory tool called '{name}'."

    def remember(self, arguments: dict) -> str:
        fact = _fact(arguments)
        self.store.append_memory_fact(self.user_id, self.public, fact)
        return "Saved."

    def add_cash(self, arguments: dict) -> str:
        amount = arguments.get("amount")
        # bool is a subclass of int, so rule it out explicitly
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            raise ValueError(
                "amount is missing or invalid: give a positive whole number of dollars, "
                "e.g. 50 for $50."
            )
        note = arguments.get("note") or None
        timestamp = None
        if arguments.get("timestamp"):
            try:
                timestamp = datetime.fromisoformat(str(arguments["timestamp"]))
            except ValueError:
                raise ValueError("timestamp must be an ISO date and time, e.g. 2026-12-11T09:30:00.")
            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(tzinfo=UTC)
        self.store.add_cash(self.user_id, amount*100, note, timestamp)
        return f"Added ${amount:,.2f}."

