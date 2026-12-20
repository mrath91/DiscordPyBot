from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Protocol

from ollama import AsyncClient
from openai import AsyncOpenAI

log = logging.getLogger(__name__)

# The servers LLMService can talk to. "openai" is any OpenAI-compatible
# server; here, llama.cpp's llama-server.
BACKENDS = ("ollama", "openai")

# Ollama option names that the OpenAI API has its own parameter for. Any
# other option (top_k, min_p, repeat_penalty, ...) is passed through as is:
# llama-server reads those under the same names.
_OPENAI_PARAMS = {
    "temperature": "temperature",
    "top_p": "top_p",
    "seed": "seed",
    "stop": "stop",
    "num_predict": "max_tokens",
}


class Tools(Protocol):
    """
    Anything that can offer tools to the model and run them: every toolset
    in tools/ fits, and so does a small fake in tests. LLMService only needs
    these two methods, so it never has to know what the tools do.

    ollama_tools' format ({"type": "function", "function": {...}}) is also
    the OpenAI format, so the same definitions work with either backend.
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


@dataclass
class _ToolCall:
    """One tool call the model asked for, the same whichever backend it came from."""
    name: str
    arguments: dict
    id: str = ""                # OpenAI pairs each result with its call by this ID
    error: str | None = None    # set when the arguments couldn't be read


@dataclass
class _Reply:
    """One response from the model, the same whichever backend it came from."""
    content: str
    tool_calls: list[_ToolCall] = field(default_factory=list)
    # The model's message as the backend wants it sent back in the conversation
    message: Any = None


class LLMService:
    """
    One configured model: which model, the server running it, and the
    settings it runs with.

    Takes plain chat messages ({"role": ..., "content": ...}) and returns the
    reply text. Knows nothing about Discord or the models in models/, so it
    can be swapped or faked in tests without touching anything else.

    Make one per job (e.g. chatting, compacting memory), each with its own
    model and settings. Give tools only to the ones that should use them.
    """

    def __init__(
        self,
        model: str,
        backend: str = "ollama",
        base_url: str | None = None,
        api_key: str | None = None,
        client: AsyncClient | AsyncOpenAI | None = None,
        think: bool | str = False,
        options: dict | None = None,
        tools: Tools | None = None,
        max_tool_calls: int = 5,
    ) -> None:
        if backend not in BACKENDS:
            raise ValueError(f"Unknown LLM backend '{backend}': use one of {', '.join(BACKENDS)}")
        self.model = model
        self.backend = backend
        # Async, so the bot keeps handling other channels while the model works.
        # Ollama defaults to this machine (http://localhost:11434). The OpenAI
        # client needs base_url, e.g. llama-server's http://localhost:8080/v1;
        # llama-server only checks the key if it was started with --api-key.
        if client is not None:
            self.client = client
        elif backend == "openai":
            self.client = AsyncOpenAI(base_url=base_url, api_key=api_key or "no-key")
        else:
            self.client = AsyncClient(host=base_url)
        # Let reasoning models think before answering: True/False, or an
        # effort ("low", "medium", "high") for models like gpt-oss
        self.think = think
        self.options = options or {}        # Ollama-style settings, e.g. {"temperature": 0.7}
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
            if self.backend == "openai":
                reply = await self._complete_openai(messages, tool_definitions)
            else:
                reply = await self._complete_ollama(messages, tool_definitions)

            if not reply.tool_calls:
                return strip_thinking(reply.content)

            # Keep the model's request in the conversation, then answer each call
            messages.append(reply.message)
            for call in reply.tool_calls:
                log.info("Tool call: %s(%s)", call.name, call.arguments)
                if call.error:
                    result = f"Error: {call.error}"
                elif tools:
                    result = await tools.call(call.name, call.arguments)
                else:
                    result = f"Error: no tools are available, so '{call.name}' can't be called."
                messages.append(self._tool_result(call, result))

        return "Sorry, I couldn't finish working that out."

    # --- Backends -------------------------------------------------------------

    async def _complete_ollama(self, messages: list, tool_definitions: list[dict] | None) -> _Reply:
        response = await self.client.chat(
            model=self.model,
            messages=messages,
            think=self.think,
            options=self.options,
            tools=tool_definitions,
        )
        message = response.message
        return _Reply(
            content=message.content or "",
            tool_calls=[
                _ToolCall(name=call.function.name, arguments=call.function.arguments or {})
                for call in message.tool_calls or []
            ],
            message=message,    # Ollama takes its own message object back as is
        )

    async def _complete_openai(self, messages: list, tool_definitions: list[dict] | None) -> _Reply:
        # Options the API names itself go as parameters; the rest (top_k, min_p,
        # ...) go in the request body for llama-server to read
        params = {_OPENAI_PARAMS[k]: v for k, v in self.options.items() if k in _OPENAI_PARAMS}
        extra_body = {k: v for k, v in self.options.items() if k not in _OPENAI_PARAMS}
        # llama-server hands these to the model's chat template (it must be
        # started with --jinja, which tool calling needs anyway): an effort
        # for gpt-oss, or thinking on/off for models like qwen3
        if isinstance(self.think, str):
            extra_body["chat_template_kwargs"] = {"reasoning_effort": self.think}
        else:
            extra_body["chat_template_kwargs"] = {"enable_thinking": self.think}

        response = await self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            # The API rejects tools=None, so it's left out when there are none
            **({"tools": tool_definitions} if tool_definitions else {}),
            extra_body=extra_body,
            **params,
        )
        message = response.choices[0].message

        tool_calls = []
        for call in message.tool_calls or []:
            # Arguments arrive as a JSON string, which a small model can get wrong:
            # the error goes back to the model as the result, so it can try again
            try:
                arguments = json.loads(call.function.arguments or "{}")
                error = None if isinstance(arguments, dict) else "the arguments must be a JSON object."
            except json.JSONDecodeError:
                arguments, error = {}, "the arguments weren't valid JSON."
            tool_calls.append(_ToolCall(
                name=call.function.name,
                arguments=arguments if isinstance(arguments, dict) else {},
                id=call.id,
                error=error,
            ))

        return _Reply(
            content=message.content or "",
            tool_calls=tool_calls,
            # Sent back as a plain dict: the API needs the calls, with their IDs,
            # to match each tool result to its call
            message={
                "role": "assistant",
                "content": message.content or "",
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {"name": call.function.name, "arguments": call.function.arguments},
                    }
                    for call in message.tool_calls or []
                ],
            },
        )

    def _tool_result(self, call: _ToolCall, result: str) -> dict:
        """A tool's result as a message, in the backend's format."""
        if self.backend == "openai":
            return {"role": "tool", "tool_call_id": call.id, "content": result}
        return {"role": "tool", "tool_name": call.name, "content": result}
