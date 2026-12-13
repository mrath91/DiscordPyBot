"""
The tools the chat model calls for the current time. No user is involved, so
one instance serves every reply (see __main__.py).
"""
from __future__ import annotations
from datetime import datetime, UTC
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# The tools TimeTools offers, for startup to list
TOOL_NAMES = ("get_current_UTC_timestamp", "get_current_datetime_timestamp")


class TimeTools:
    """
    Current-time tools. Fits LLMService's Tools protocol (ollama_tools +
    call), like every toolset in tools/.
    """

    def ollama_tools(self) -> list[dict]:
        """This toolset's tools, in the format Ollama's chat(tools=...) expects."""
        return [{
            "type": "function",
            "function": {
                "name": "get_current_UTC_timestamp",
                "description": "Get the current time as a Unix timestamp (seconds since 1970, UTC).",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_current_datetime_timestamp",
                "description": "Get the current date and time in a timezone.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "timezone": {
                            "type": "string",
                            "description": "An IANA timezone name, e.g. America/New_York or Europe/London.",
                        },
                    },
                    "required": ["timezone"],
                },
            },
        }]

    async def call(self, name: str, arguments: dict) -> str:
        """
        Runs the tool and returns its result as text. Anything wrong with the
        call comes back as text too, so the model can correct itself.
        """
        try:
            if name == "get_current_UTC_timestamp":
                return str(datetime.now(UTC).timestamp())
            if name == "get_current_datetime_timestamp":
                return self.current_datetime(arguments)
        except ValueError as e:
            return f"Error: {e}"
        return f"Error: there's no time tool called '{name}'."

    def current_datetime(self, arguments: dict) -> str:
        name = str(arguments.get("timezone") or "").strip()
        if not name:
            raise ValueError("timezone is missing: give an IANA name, e.g. America/New_York.")
        try:
            zone = ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(
                f"'{name}' isn't a known timezone: use an IANA name, e.g. America/New_York."
            ) from None
        now = datetime.now(UTC).astimezone(zone)
        return f"{now:%A, %B %d, %Y, %H:%M} {now.tzname()} ({now.isoformat(timespec='seconds')})"
