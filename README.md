# DiscordPyBot

A Discord chatbot that runs on a local [Ollama](https://ollama.com) model. It remembers each person it talks to, and it can call tools (stock prices, for now) through an MCP server.

- **Local model.** Every reply comes from a model running on your machine. No hosted LLM API is used.
- **Per-user memory.** When a channel's history gets long, the oldest messages are summarized into a memory for each person who wrote them. The bot then uses that memory in later replies.
- **Separate public and private memory.** Conversations in server channels go into a person's public memory. DMs go into their private memory, and the bot only uses private memory in DMs.
- **Tools.** The chat model can call tools served by `mcp_server/`, such as looking up and comparing stock prices.

## Requirements

- Python 3.10 or newer
- [Ollama](https://ollama.com), running locally, with the models named in `config.py` pulled (by default `qwen3.8:latest`):
  ```sh
  ollama pull qwen3.8:latest
  ```
- A Discord bot application. In the [Discord Developer Portal](https://discord.com/developers/applications), under **Bot**, turn on **Message Content Intent**. Without it, the bot receives messages with empty text.

## Setup

```sh
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt     # installs this project in editable mode, with its dependencies
```

Create a `.env` file in the project folder:

```sh
DISCORD_TOKEN=your-bot-token
CHANNEL_IDS=123456789012345678,234567890123456789   # optional
DATA_DIR=data                                       # optional, this is the default
```

`.env` is in `.gitignore`. Never commit your token.

## Running

From the project folder:

```sh
python .
```

This starts the MCP tool server, prints the tools it found, and connects to Discord. Stop it with Ctrl+C.

## When the bot replies

| Where | Replies when |
|---|---|
| DMs | Always |
| Channels listed in `CHANNEL_IDS` | Every message |
| Any other channel | Only when the bot is mentioned |

The bot never replies to other bots, including itself.

## Configuration

Settings live in [config.py](config.py). The main ones:

| Setting | Default | Meaning |
|---|---|---|
| `CHAT_MODEL` | `qwen3.8:latest` | Ollama model that writes replies |
| `COMPACTION_MODEL` | `qwen3.8:latest` | Ollama model that summarizes history into memory |
| `TEMPERATURE` | `0.7` | Chat model temperature |
| `COMPACTION_TEMPERATURE` | `0.2` | Memory model temperature. It's lower so summaries stick to what was said. |
| `THINK` | `False` | Let reasoning models think before answering |
| `LLM_OPTIONS` | `{}` | Extra Ollama options for the chat model |
| `MAX_MESSAGE_LENGTH` | `20` | Number of messages a channel keeps before it is compacted |
| `COMPACT_MESSAGE_LENGTH` | `10` | Number of the oldest messages summarized and removed in each compaction |

The bot's instructions are in `prompts/`:

- `general_chat.md`: how the bot chats.
- `memory_management.md`: how the memory model writes and updates a person's memory.

Edit these to change the bot's personality or what it remembers. No code changes are needed.

## How memory works

1. Each channel or DM keeps its recent messages in `data/channels/<channel id>.json`.
2. When a channel has more than `MAX_MESSAGE_LENGTH` messages, the oldest `COMPACT_MESSAGE_LENGTH` are summarized in the background. Each person who wrote one of those messages gets their memory updated.
3. The messages are removed from the history only after the new memories are saved. If summarizing fails, nothing is lost, and compaction tries again after the next message.

Memory is stored as markdown, one folder per person:

```
data/
  users/<user id>/
    profile.json    # names and past display names
    memory.md       # public memory, from server channels
    private.md      # private memory, from DMs
  channels/<channel id>.json
```

`data/` holds people's conversations and is in `.gitignore`. Don't commit it.

## Project layout

```
__main__.py          Starts everything: builds each part and connects them
bot.py               Discord: connects, decides whether to reply, shows "typing"
config.py            Settings, read from the environment and .env
models/              Data only (Msg, User, Channel). No Discord code and no file access.
services/
  message_service.py Handles each message: records it, replies, starts compaction
  llm_service.py     Calls an Ollama model, running any tools it asks for
  memory_service.py  Summarizes messages into a person's memory
  mcp_service.py     Starts the MCP server and calls its tools
  file_service.py    All reading and writing of data/
utils/               Small shared helpers (e.g. the transcript format)
mcp_server/          The MCP tool server, run as a subprocess
prompts/             The models' instructions, as markdown
```

`__main__.py` is the only file that knows about every part. Every other part is given what it needs when it's created, so it can be tested on its own with stand-ins.

## Adding tools

All tool files share the one server created in `mcp_server/server.py`. To add a tool file:

1. Create `mcp_server/<name>_tools.py`:
   ```python
   from mcp_server.server import mcp

   @mcp.tool()
   def my_tool(arg: str) -> str:
       """What the tool does. The model reads this to decide when to call it."""
       ...
   ```
2. Import it in `mcp_server/__main__.py`:
   ```python
   import mcp_server.<name>_tools
   ```

On the next start, the new tools are listed and the chat model can use them.

- **Don't print to stdout in tool files.** The bot talks to the server through stdout. Use `logging`, or `print(..., file=sys.stderr)`.
- **Tool names must be unique** across all tool files.
- **Use `async def` for slow tools**, such as network calls, so they don't hold up the server.

## Troubleshooting

- **`KeyError: 'DISCORD_TOKEN'`**: `.env` is missing, or doesn't set `DISCORD_TOKEN`.
- **The bot is online but replies to empty messages, or doesn't reply**: Message Content Intent is off in the Developer Portal.
- **Connection errors from Ollama**: Ollama isn't running, or the model in `config.py` hasn't been pulled (`ollama list`).
- **`PyNaCl is not installed, voice will NOT be supported`**: this is harmless. The bot doesn't use voice.
