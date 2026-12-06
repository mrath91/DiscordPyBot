from __future__ import annotations

from ollama import AsyncClient


class LLMService:
    """
    One configured model: which model, and the settings it runs with.

    Takes plain chat messages ({"role": ..., "content": ...}) and returns the
    reply text. Knows nothing about Discord or the models in models/, so it
    can be swapped or faked in tests without touching anything else.

    Make one per job (e.g. chatting, compacting memory), each with its own
    model and settings.
    """

    def __init__(
        self,
        model: str,
        client: AsyncClient | None = None,
        think: bool = False,
        options: dict | None = None,
    ) -> None:
        
        self.model = model
        # Async, so the bot keeps handling other channels while the model works.
        # Defaults to Ollama on this machine (http://localhost:11434).
        self.client = client or AsyncClient()
        self.think = think                  # Let reasoning models think before answering
        self.options = options or {}        # Ollama settings, e.g. {"temperature": 0.7}

    async def chat(self, messages: list[dict]) -> str:
        """The model's reply to the messages, as plain text."""
        response = await self.client.chat(
            model=self.model,
            messages=messages,
            think=self.think,
            options=self.options,
        )
        return response.message.content or ""
