"""LLM agents. Each one is a model plus a system prompt from prompts/."""
from discordpybot.agents.base import Agent
from discordpybot.agents.chat import ChatAgent
from discordpybot.agents.memory import MemoryAgent

__all__ = ["Agent", "ChatAgent", "MemoryAgent"]
