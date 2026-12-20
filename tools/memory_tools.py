"""
The tool the chat model calls to remember things about the person it's talking to.

Built fresh for every reply, bound to that reply's user and to public or
private memory. The model only ever supplies the fact, never whose memory it
is, so it can't write to anyone else's.

The model only adds facts. Merging them into the summary, fixing what has
changed and dropping what's stale is the rewrite's job (see
MemoryService.rewrite_memory), which a small model does far more reliably
in one go than through many small edits.
"""
from __future__ import annotations
import re

from db.store import Store

# The tools MemoryTools offers. They're built per reply, so this is how
# startup can list them before any reply exists.
TOOL_NAMES = ("remember",)


# What trading-account data looks like in a fact. The account keeps its own
# records, and memory must never hold a copy: it goes stale at once, and the
# model would quote it instead of looking it up. A general interest in
# investing ("Into stock trading", "Follows Tesla news") doesn't match.
_ACCOUNT_PATTERNS = [re.compile(pattern, re.IGNORECASE) for pattern in (
    r"\b[\d,.]+\s+shares?\b",                              # "50 shares of MSFT"
    r"\bshort(ed|ing)\b|\bshort (position|sale|sell)|\bcover(ed|ing)?\b.{0,20}\bshort",
    r"\bportfolio\b",
    r"\b(trading|brokerage|investment|play[- ]?money|paper|stock) account\b",
    r"\baccount (balance|value|summary|total)\b",
    r"\b(cash|account) balance\b",
    r"\$[\d,.]+[kmb]?\b.{0,25}\b(in )?cash\b",                  # "$38,100 in cash"
    r"\b(un)?realized\b|\bP\s?[/&]\s?L\b|\bprofit and loss\b",
    r"\b(long|short|stock|open) positions?\b",
    r"\bholdings?\b",
    r"\b(bought|buys?|buying|sold|sells?|selling|owns?|holds?|invested)\b.{0,30}\b(stocks?|shares?|ETFs?)\b",
)]
# A trade written with a ticker: "Bought 50 MSFT", "Sold 10 shares of TSLA".
# Checked case-sensitively, since tickers are capitals.
_TICKER_TRADE = re.compile(
    r"\b(?i:bought|buy|buys|sold|sell|sells|short|shorted|covered|owns|holds)\b\s+[\d,.]+\s+"
    r"(?i:shares?\s+of\s+)?[A-Z]{1,5}\b"
)


def is_account_fact(text: str) -> bool:
    """Whether text is about the user's trading account, which memory never keeps."""
    return bool(_TICKER_TRADE.search(text)) or any(p.search(text) for p in _ACCOUNT_PATTERNS)


def strip_account_lines(text: str) -> str:
    """text without any line that's about the trading account (for summaries)."""
    return "\n".join(line for line in text.splitlines() if not is_account_fact(line))


def clean_fact(text: str, max_length: int) -> str:
    """
    One fact, ready to save as a "- " bullet: a leading bullet and any
    newlines are dropped. Raises ValueError if it's empty, about the trading
    account, or longer than max_length characters.
    Shared by the remember tool and memory extraction, so both save facts
    the same way.
    """
    fact = " ".join(text.strip().lstrip("-*• ").split())
    if not fact:
        raise ValueError("fact is missing or empty.")
    if is_account_fact(fact):
        raise ValueError(
            "that's trading account data, which is never saved to memory: the account "
            "keeps its own records. Don't save it; use account_summary when you need it."
        )
    if len(fact) > max_length:
        raise ValueError(
            f"fact is {len(fact)} characters; keep it to one fact, under {max_length}."
        )
    return fact


class MemoryTools:
    """
    The memory tool for one reply. Fits LLMService's Tools protocol
    (ollama_tools + call), like every toolset in tools/.
    """

    def __init__(
        self, store: Store, user_id: int, public: bool, max_fact_length: int, fact_style: str = "",
    ) -> None:
        self.store = store
        self.user_id = user_id      # whose memory: the person being answered
        self.public = public        # False in DMs: private memory, only used in DMs
        self.max_fact_length = max_fact_length  # longest fact it saves, in characters
        # How to word a fact (prompts/shared/fact_style.md). It's in the tool's
        # description because that's what the model reads as it writes one.
        self.fact_style = fact_style

    def ollama_tools(self) -> list[dict]:
        """This toolset's tools, in the format Ollama's chat(tools=...) expects."""
        # The model decides when to call a tool from its description alone
        return [{
            "type": "function",
            "function": {
                "name": "remember",
                "description": (
                    "Save something new and lasting about the person you're replying "
                    "to: their job, a preference, someone in their life, a plan, or a "
                    "change to something you remember (e.g. 'Moved from Denver to "
                    "Austin'). Not small talk, and not what you already remember. "
                    "One fact per call, specific and self-contained, keeping the names "
                    f"and details that make it useful later. How to word it:\n{self.fact_style}"
                ).strip(),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "fact": {
                            "type": "string",
                            "description": (
                                f"One specific fact, under {self.max_fact_length} characters, "
                                "e.g. 'Works night shifts as a nurse'."
                            ),
                        },
                    },
                    "required": ["fact"],
                },
            },
        }]

    async def call(self, name: str, arguments: dict) -> str:
        """
        Runs the tool and returns its result as text. Anything wrong with the
        call comes back as text too, so the model can correct itself.
        """
        try:
            if name == "remember":
                return self.remember(arguments)
        except ValueError as e:
            return f"Error: {e}"
        return f"Error: there's no memory tool called '{name}'."

    def remember(self, arguments: dict) -> str:
        fact = clean_fact(str(arguments.get("fact") or ""), self.max_fact_length)
        self.store.append_memory_fact(self.user_id, self.public, fact)
        return "Saved."
