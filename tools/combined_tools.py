"""
Several sets of tools offered to the model as one, e.g. the shared stock
tools plus one reply's memory tools.
"""
from __future__ import annotations

from services.llm_service import Tools


class CombinedTools:
    """
    Fits LLMService's Tools protocol, like each of the toolsets it wraps:
    the model sees all their tools together, and each call goes to the
    toolset the tool came from.
    """

    def __init__(self, *toolsets: Tools | None) -> None:
        # None is skipped, so an optional toolset (e.g. an LLM with no tools) can be passed as is
        self._toolsets = [toolset for toolset in toolsets if toolset is not None]
        # Which toolset each tool name belongs to. If two offer the same name,
        # the first one passed in wins.
        self._owners: dict[str, Tools] = {}
        for toolset in self._toolsets:
            for tool in toolset.ollama_tools():
                self._owners.setdefault(tool["function"]["name"], toolset)

    def ollama_tools(self) -> list[dict]:
        """Every toolset's tools, in one list (a repeated name only once)."""
        return [
            tool
            for toolset in self._toolsets
            for tool in toolset.ollama_tools()
            if self._owners[tool["function"]["name"]] is toolset
        ]

    async def call(self, name: str, arguments: dict) -> str:
        """Runs the tool in whichever toolset has it."""
        owner = self._owners.get(name)
        if owner is None:
            return f"Error: there's no tool called '{name}'."
        return await owner.call(name, arguments)
