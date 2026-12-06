from __future__ import annotations

from models.msg import Msg
from models.user import User
from services.llm_service import LLMService
from services.transcript import format_transcript


def strip_code_fence(text: str) -> str:
    """Removes a ``` wrapper around the whole reply, which models sometimes add anyway."""
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        text = text[3:-3]
        # Drop a language tag on the opening fence, e.g. ```markdown
        first_line, _, rest = text.partition("\n")
        if first_line.strip().isalpha():
            text = rest
    return text.strip()


class MemoryService:
    """
    Turns a conversation into an updated memory for one person.

    Only summarizes: it doesn't change the user, touch files or know about
    channels. MessageService decides when to compact and saves the result,
    so this can be tested with a fake LLM and a few Msg objects.
    """

    def __init__(self, memory_llm: LLMService, memory_prompt: str) -> None:
        self.memory_llm = memory_llm
        self.prompt = memory_prompt    # instructions for the memory model (prompts/memory_management.md)

    async def update_memory(self, user: User, messages: list[Msg], private: bool) -> str:
        """
        The user's complete new memory (private or public), with whatever is
        worth keeping from these messages merged in.

        Returns the current memory unchanged if the model replies with nothing,
        so a bad reply can never erase what's already remembered.
        """
        current = user.get_memory(private)
        request = (
            f"Person: {user.name}\n\n"
            f"Current memory:\n{current or '(empty)'}\n\n"
            f"Conversation:\n{format_transcript(messages, user.user_id)}"
        )
        reply = await self.memory_llm.chat([
            {"role": "system", "content": self.prompt},
            {"role": "user", "content": request},
        ])
        return strip_code_fence(reply) or current
