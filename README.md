# DiscordPyBot

A Discord chatbot that runs on a local [Ollama](https://ollama.com) model. It remembers each person it talks to, and it can call tools for stock prices, NFL standings and the time.

- **Local model.** Every reply comes from a model running on your machine. No hosted LLM API is used.
- **Per-user memory.** The bot saves lasting facts about the people in its conversations, both while it replies and from a background read of each channel's messages, and keeps them merged into a summary per person. It uses that memory in later replies.
- **Separate public and private memory.** Facts learned in server channels go into a person's public memory. Facts learned in DMs go into their private memory, and the bot only uses private memory in DMs.
- **Tools.** The chat model can call tools in `tools/`: current and historical stock prices, stock comparisons, NFL standings, and the time in any timezone. It's told to check a tool before answering anything that changes, rather than guessing.

## Requirements

- Python 3.10 or newer
- [Ollama](https://ollama.com), running locally, with the models named in `config.py` pulled (by default `gpt-oss:20b`):
  ```sh
  ollama pull gpt-oss:20b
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

This prints the tools the chat model can call, opens the database, and connects to Discord. Stop it with Ctrl+C.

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
| `CHAT_MODEL` | `gpt-oss:20b` | Ollama model that writes replies |
| `TEMPERATURE` | `0.6` | Chat model temperature |
| `THINK` | `"low"` | Let reasoning models think before answering |
| `LLM_OPTIONS` | `{}` | Extra Ollama options for the chat model |
| `MAX_MESSAGE_HISTORY` | `20` | How many of a channel's most recent messages the model sees |
| `MAX_TOOL_CALLS` | `8` | How many rounds of tool calls the model may make in one reply |
| `MEMORY_REWRITE_AFTER` | `5` | Rewrite a person's memory summary once this many facts were added |
| `MEMORY_MAX_CHARS` | `2000` | Longest a rewritten memory summary may be |
| `MEMORY_MAX_FACT_CHARS` | `300` | Longest single fact the bot saves to memory |
| `MEMORY_TEMPERATURE` | `0.2` | Temperature for memory extraction and rewrites |
| `MEMORY_EXTRACT_AFTER` | `10` | Read a channel for facts once it has this many unread messages from people |
| `MEMORY_EXTRACT_BATCH` | `40` | Most messages read for facts at a time |
| `ACCOUNT_STARTING_CASH_CENTS` | `10_000_000` | What a new trading account starts with, in cents ($100,000) |
| `ACCOUNT_SHORT_MARGIN` | `1.5` | Cash needed before buying or shorting, as a multiple of all short positions' value (must be over 1) |

The bot's instructions are in `prompts/general_chat.md`: its personality (easygoing and a little playful, but accurate), when to use tools, how it chats, and what it remembers and how. Edit it to change any of those; `prompts/memory_extraction.md` controls which facts are picked out of conversations, and `prompts/memory_consolidation.md` how memory summaries are written. No code changes are needed.

## How memory works

Everything is stored in one SQLite database, `data/bot.db`:

- **Messages:** every message the bot answers, and its replies. The model sees a channel's last `MAX_MESSAGE_HISTORY` of them.
- **Memory:** one markdown summary per person, public (learned in servers) and private (learned in DMs, only used in DMs). Each reply, the model is shown the summary for the person it's answering.

New facts are appended below the summary in two ways:

- **While replying.** The chat model can call the `remember` tool. The tool is built for each reply and bound in code to the person being answered, and to public or private memory, so the model can never write to anyone else's memory.
- **In the background.** Each channel keeps track of the last message read for facts. Once `MEMORY_EXTRACT_AFTER` messages from people haven't been read, a background job reads up to `MEMORY_EXTRACT_BATCH` of them and, for each person who wrote one, asks the model for new facts about them (`prompts/memory_extraction.md`). Facts go into that person's public memory for a server channel, or private memory for a DM. If the model can't be reached, the messages stay unread and are tried again after the next message.

Once `MEMORY_REWRITE_AFTER` facts have been added, a background job has the model rewrite the whole summary with them merged in (`prompts/memory_consolidation.md`), keeping it under `MEMORY_MAX_CHARS`. If the rewrite looks broken (empty, far too long, or most of the memory gone), it's not saved, and it's tried again after that person's next message, or the next time their facts are extracted.

To fill in a channel's history from Discord (for example after a fresh start), stop the bot and run:

```sh
python -m utils.channel_scraper
```

`data/` holds people's conversations and is in `.gitignore`. Don't commit it.

## Project layout

```
__main__.py          Starts everything: builds each part and connects them
bot.py               Discord: connects, decides whether to reply, shows "typing"
config.py            Settings, read from the environment and .env
db/
  data_models/       The database tables, grouped by area (base.py is shared)
    chat_models/     Users, channels, messages
    memory_models/   Memory summaries, extraction progress
    account_models/  Cash, ledger, tickers, price history
  store.py           All reading and writing of the database
services/
  message_service.py Handles each message: saves it, replies, saves the reply
  memory_service.py  Keeps memory up to date: fact extraction and summary rewrites, in the background
  account_service.py The trading game's rules, and the per-reply account tools built from them
  llm_service.py     Calls an Ollama model, running any tools it asks for
tools/
  stock_tools.py     Stock prices, history and comparisons (shared by every reply)
  time_tools.py      The current time in any timezone (shared)
  nfl_tools.py       NFL standings (shared)
  memory_tools.py    The remember tool, bound to one person
  account_tools.py   The trading-account tools, bound to one person
  combined_tools.py  Offers several sets of tools to the model as one
utils/               Small helpers: the transcript format, the channel history scraper
prompts/             The models' instructions, as markdown
```

`__main__.py` is the only file that knows about every part. Every other part is given what it needs when it's created, so it can be tested on its own with stand-ins.

## Adding tools

Every tool lives in `tools/`, as a class with two methods:

- `ollama_tools()` returns the tools' definitions. The model decides when to call a tool from its description alone, so write it for the model.
- `call(name, arguments)` runs one and returns its result as text. Return errors as text too (e.g. `"Error: symbol is missing"`), so the model can correct itself; never raise.

Copy `tools/time_tools.py` for a small example. Then decide where the class is created:

| Kind of tool | Where it's created | Examples |
|---|---|---|
| Public or shared data, no user involved | Once, in `__main__.py`'s `CombinedTools(...)` | Stock prices, NFL standings, the time |
| Reads or writes one person's data | Per reply, with that person's user ID: in a service's `tools_for`, like `MemoryService.tools_for` and `AccountService.tools_for` | `remember` (memory); account and trading tools |

A per-user tool takes the user's ID when it's created, and the model never supplies it, so it can't touch anyone else's data. Database queries go in `db/store.py` as `Store` methods, not in the tool itself.

- **Tool names must be unique** across all toolsets. If two share a name, the first one passed to `CombinedTools` wins.
- **Run blocking calls off the event loop** with `asyncio.to_thread`, e.g. network fetches like `yfinance`. Otherwise the whole bot, Discord included, waits for them.
- **Add each tool's name to the file's `TOOL_NAMES`**, which startup prints.

## Troubleshooting

- **`KeyError: 'DISCORD_TOKEN'`**: `.env` is missing, or doesn't set `DISCORD_TOKEN`.
- **The bot is online but replies to empty messages, or doesn't reply**: Message Content Intent is off in the Developer Portal.
- **`no such column` errors after changing a model in `db/data_models/`**: the database only creates missing tables; it never changes existing ones. Rename the column with `ALTER TABLE`, or delete `data/bot.db` to start fresh.
- **Connection errors from Ollama**: Ollama isn't running, or the model in `config.py` hasn't been pulled (`ollama list`).
- **`PyNaCl is not installed, voice will NOT be supported`**: this is harmless. The bot doesn't use voice.
