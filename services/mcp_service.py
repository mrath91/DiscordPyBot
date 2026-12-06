from __future__ import annotations

import sys
from pathlib import Path

from mcp import Client, StdioServerParameters


class MCPService:
    """
    Starts an MCP server as a subprocess and connects to it.

    Use it with `async with`: entering starts the server and fetches its
    tools; leaving shuts the server down.

        async with MCPService("mcp_server.stock_tools", cwd=...) as tools:
            tools.ollama_tools()             # tool definitions for the LLM
            await tools.call("get_stock_price", {"symbol": "AAPL"})
    """

    def __init__(self, module: str, cwd: Path) -> None:
        # Run the server with the same Python as the bot, so it has the same
        # packages installed: python -m <module>
        self._client = Client(
            StdioServerParameters(command=sys.executable, args=["-m", module], cwd=str(cwd))
        )
        self.tools: list = []   # the server's tools (mcp.types.Tool), filled in on start

    async def __aenter__(self) -> MCPService:
        await self._client.__aenter__()
        self.tools = (await self._client.list_tools()).tools
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self._client.__aexit__(*exc_info)

    def ollama_tools(self) -> list[dict]:
        """The server's tools, in the format Ollama's chat(tools=...) expects."""
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description or "",
                    "parameters": tool.input_schema,
                },
            }
            for tool in self.tools
        ]

    async def call(self, name: str, arguments: dict) -> str:
        """
        Runs a tool and returns its result as text, ready to give back to the
        model. Errors come back as text too, so the model can tell the user
        instead of the bot crashing.
        """
        try:
            result = await self._client.call_tool(name, arguments)
        except Exception as e:
            return f"Error: tool '{name}' failed: {e}"
        text = "\n".join(block.text for block in result.content if hasattr(block, "text"))
        return f"Error: {text}" if result.is_error else text
