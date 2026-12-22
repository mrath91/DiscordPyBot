"""
The tool the chat model calls to search what was said earlier in the
conversation it's in.

Built fresh for every reply, bound to that reply's channel (or DM) and to the
message being answered. The model only ever supplies the words to look for,
never where to look, so it can't search another channel or anyone's DMs.

Searching uses the messages' full-text index, ranked by BM25 (see
Store.search_messages). It matches words, not meaning.
"""
from __future__ import annotations

from datetime import UTC, tzinfo

from db.store import Store
from db.data_models import Msg

# The tools ChatTools offers. They're built per reply, so this is how
# startup can list them before any reply exists.
TOOL_NAMES = ("search_chat",)

# Longest message text shown per result, in characters, so a few long
# messages can't swamp the model's context
RESULT_CHARS = 300


class ChatTools:
    """
    The chat search tool, bound to one channel. Fits LLMService's Tools
    protocol (ollama_tools + call), like every toolset in tools/.
    """

    def __init__(
        self, store: Store, channel_id: int, before: int,
        timezone: tzinfo | None, max_results: int = 6,
    ) -> None:
        """
        before: the discord_id of the message being answered. Only messages
        sent before it are searched, so the question doesn't find itself.
        timezone: the zone result dates are shown in (None: the machine's own).
        max_results: most messages a search returns. Fixed here, not chosen
        by the model, so a search can't swamp its context.
        """
        self.store = store
        self.channel_id = channel_id
        self.before = before
        self.timezone = timezone
        self.max_results = max_results

    def ollama_tools(self) -> list[dict]:
        """This toolset's tools, in the format Ollama's chat(tools=...) expects."""
        # The model decides when to call a tool from its description alone
        return [{
            "type": "function",
            "function": {
                "name": "search_chat",
                "description": (
                    "Search the earlier messages in this channel (or this DM), yours "
                    "included, for what was actually said: use it when someone asks "
                    "what was said before, e.g. \"remember when...\", \"what did Sam say "
                    "about...\", \"what was that place we talked about?\". Different from "
                    "your memory, which holds lasting facts about people. It matches "
                    "words, not meaning: search for the distinctive words the message "
                    "would have used, not a question. Returns up to "
                    f"{self.max_results} messages, oldest first, with their dates."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "A few words to look for, e.g. 'tacos friday'.",
                        },
                    },
                    "required": ["query"],
                },
            },
        }]

    async def call(self, name: str, arguments: dict) -> str:
        """
        Runs the tool and returns its result as text. Anything wrong with the
        call comes back as text too, so the model can correct itself.
        """
        if name != "search_chat":
            return f"Error: there's no chat tool called '{name}'."
        query = str(arguments.get("query") or "").strip()
        if not query:
            return "Error: query is missing."
        # Called directly, not in a thread: an indexed search takes milliseconds
        return self.search_chat(query)

    def search_chat(self, query: str) -> str:
        """The messages best matching query, as text for the model."""
        messages = self.store.search_messages(
            self.channel_id, query, self.max_results, before=self.before
        )
        if not messages:
            return f"No earlier messages here match '{query}'. Try other words, or say you don't recall."
        lines = [f"Earlier messages matching '{query}', oldest first (\"Bot\" lines are your own replies):"]
        lines += [self._result_line(msg) for msg in messages]
        return "\n".join(lines)

    def _result_line(self, msg: Msg) -> str:
        """One message as "Mon Dec 14, 2026 Alice: ...", its text cut to RESULT_CHARS."""
        # Stored in UTC, read back without a zone (see Msg.sent_at)
        sent = msg.sent_at.replace(tzinfo=UTC).astimezone(self.timezone)
        speaker = "Bot" if msg.from_bot else msg.author_name
        text = " ".join(msg.content.split())
        if len(text) > RESULT_CHARS:
            text = text[:RESULT_CHARS] + "…"
        return f"{sent:%a %b %d, %Y} {speaker}: {text}"
