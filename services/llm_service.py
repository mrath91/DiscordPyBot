from __future__ import annotations

import logging
from typing import Protocol

from ollama import AsyncClient

log = logging.getLogger(__name__)


class Tools(Protocol):
    """
    Anything that can offer tools to the model and run them: every toolset
    in tools/ fits, and so does a small fake in tests. LLMService only needs
    these two methods, so it never has to know what the tools do.
    """

    def ollama_tools(self) -> list[dict]: ...

    async def call(self, name: str, arguments: dict) -> str: ...


def strip_thinking(text: str) -> str:
    """
    Removes reasoning some models (e.g. qwen3) leak into the answer even with
    thinking off, especially after a tool call: everything up to the last
    </think> is reasoning, and only what follows is the reply.
    """
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1]
    return text.replace("<think>", "").strip()


class LLMService:
    """
    One configured model: which model, and the settings it runs with.

    Takes plain chat messages ({"role": ..., "content": ...}) and returns the
    reply text. Knows nothing about Discord or the models in models/, so it
    can be swapped or faked in tests without touching anything else.

    Make one per job (e.g. chatting, compacting memory), each with its own
    model and settings. Give tools only to the ones that should use them.
    """

    def __init__(
        self,
        model: str,
        client: AsyncClient | None = None,
        think: bool = False,
        options: dict | None = None,
        tools: Tools | None = None,
        max_tool_calls: int = 5,
    ) -> None:
        self.model = model
        # Async, so the bot keeps handling other channels while the model works.
        # Defaults to Ollama on this machine (http://localhost:11434).
        self.client = client or AsyncClient()
        self.think = think                  # Let reasoning models think before answering
        self.options = options or {}        # Ollama settings, e.g. {"temperature": 0.7}
        self.tools = tools                  # Tools the model may call, or None for none
        # How many times in one reply the model may call tools before giving up,
        # so a model that keeps calling tools can't loop forever
        self.max_tool_calls = max_tool_calls

    async def chat(self, messages: list[dict], tools: Tools | None = None) -> str:
        """
        The model's reply to the messages, as plain text.

        tools, if given, replaces self.tools for this reply only: for tools
        that belong to one reply, like memory tools bound to one user. Never
        set self.tools per reply instead: replies in different channels run
        at the same time and share this LLMService.

        If the model asks to call tools, they're run and their results given
        back to it, until it answers with text:

            messages -> model -> tool calls? -> run them -> results -> model -> ... -> text
        """
        # A copy: tool calls and results are only for this reply, and
        # shouldn't end up in the caller's list
        messages = list(messages)
        if tools is None:
            tools = self.tools
        tool_definitions = tools.ollama_tools() if tools else None

        for _ in range(self.max_tool_calls + 1):
            response = await self.client.chat(
                model=self.model,
                messages=messages,
                think=self.think,
                options=self.options,
                tools=tool_definitions,
            )
            reply = response.message

            if not reply.tool_calls:
                return strip_thinking(reply.content or "")

            # Keep the model's request in the conversation, then answer each call
            messages.append(reply)
            for call in reply.tool_calls:
                name, arguments = call.function.name, call.function.arguments or {}
                log.info("Tool call: %s(%s)", name, arguments)
                result = await tools.call(name, arguments) if tools else (
                    f"Error: no tools are available, so '{name}' can't be called."
                )
                messages.append({"role": "tool", "tool_name": name, "content": result})

        return "Sorry, I couldn't finish working that out."
