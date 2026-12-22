# DiscordPyBot

A Discord chatbot that runs on a local model, served by [Ollama](https://ollama.com) or by llama.cpp's `llama-server`. It remembers each person it talks to, runs a play-money stock trading game, and can call tools for stock prices and history, NFL standings, the time, searching earlier messages, and searching the web.

- **Local model.** Every reply comes from a model running on your machine, through Ollama or any OpenAI-compatible server such as `llama-server`. No hosted LLM API is used.
- **Per-user memory.** The bot saves lasting facts about the people in its conversations, both while it replies and from a background read of each channel's messages, and keeps them merged into a summary per person. It uses that memory in later replies.
- **Separate public and private memory.** Facts learned in server channels go into a person's public memory. Facts learned in DMs go into their private memory, and the bot only uses private memory in DMs.
- **Play-money trading.** Each person can open an account and buy, sell, short and cover real stocks at live prices. Account reports can be posted on a schedule.
- **Tables the model doesn't write.** Account reports and stock price histories are built by the tools as ready-made Discord tables and posted after the reply, so their layout never depends on the model.
- **Chat search.** Asked "remember when…", the model can search what was said earlier in the same channel or DM, ranked by relevance (BM25).
- **Web search.** The model can search the web and read pages, for news, scores and anything else that changes, and cites its sources.
- **Skills.** Extra instructions, such as the trading rules, are added to the prompt only for messages that need them, so the base prompt stays short.
- **Tools.** The chat model can call tools in `tools/` and is told to check one before answering anything that changes, rather than guessing.

See [docs/architecture.html](docs/architecture.html) for how a message flows through the bot, with diagrams. Open it in a browser: GitHub shows only its source.

## Requirements

- Python 3.10 or newer
- A local model server, either:
  - **[Ollama](https://ollama.com)** (the default), running locally, with the model named in `config.py` pulled (by default `gpt-oss:20b`):
    ```sh
    ollama pull gpt-oss:20b
    ```
  - **llama.cpp's `llama-server`**, started with `--jinja` (tool calling needs it) and a context size big enough for the prompt. `-c` is divided between the `-np` parallel slots, so `-c 32768 -np 4` gives each reply only 8,192 tokens. Give each slot at least 16,384: for example `-c 32768 -np 2`, or add `--kv-unified` so the slots share one pool.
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
CHANNEL_IDS=123456789012345678,234567890123456789   # optional: channels where the bot answers everything
REPORT_CHANNEL_ID=345678901234567890                # optional: where scheduled account reports go
DATA_DIR=data                                       # optional, this is the default

# Only to use llama-server instead of Ollama:
LLM_BACKEND=openai
LLM_BASE_URL=http://localhost:8080/v1               # optional, this is the default for openai
LLM_API_KEY=...                                     # only if llama-server was started with --api-key
```

`.env` is in `.gitignore`. Never commit your token.

## Running

From the project folder:

```sh
python .
```

This logs the tools and skills the chat model can use, opens the database, and connects to Discord. Stop it with Ctrl+C.

## When the bot replies

| Where | Replies when |
|---|---|
| DMs | Always |
| Channels listed in `CHANNEL_IDS` | Every message |
| Any other channel | Only when the bot is mentioned |

The bot never replies to other bots, including itself, and ignores messages starting with `!`.

## Configuration

Settings live in [config.py](config.py). The main ones:

| Setting | Default | Meaning |
|---|---|---|
| `LLM_BACKEND` | `ollama` | `ollama`, or `openai` for an OpenAI-compatible server like `llama-server` (from `.env`) |
| `LLM_BASE_URL` | Ollama's default, or `http://localhost:8080/v1` for `openai` | The model server's address (from `.env`) |
| `CHAT_MODEL` | `gpt-oss:20b` | The model that writes replies. `llama-server` ignores it and uses the model it was started with |
| `TEMPERATURE` | `1.0` | Chat model temperature (OpenAI's recommendation for gpt-oss) |
| `THINK` | `False` | Let reasoning models think before answering: `True`/`False`, or an effort like `"low"` |
| `LLM_OPTIONS` | `{}` | Extra model settings, e.g. `top_k`. Sent to either backend |
| `MAX_MESSAGE_HISTORY` | `16` | How many of a channel's most recent messages the model sees |
| `WEB_SEARCH_RESULTS` | `6` | Results per web search. Each one is a page fetch, and its text goes to the model |
| `WEB_PAGE_CHARS` | `4000` | Longest page text `visit_page` gives the model |
| `CHAT_SEARCH_RESULTS` | `6` | Most messages one chat search gives the model |
| `MAX_TOOL_CALLS` | `8` | How many rounds of tool calls the model may make in one reply |
| `MEMORY_REWRITE_AFTER` | `5` | Rewrite a person's memory summary once this many facts were added |
| `MEMORY_MAX_CHARS` | `2000` | Longest a rewritten memory summary may be |
| `MEMORY_MAX_FACT_CHARS` | `300` | Longest single fact the bot saves to memory |
| `MEMORY_TEMPERATURE` | `0.2` | Temperature for memory extraction and rewrites |
| `MEMORY_EXTRACT_AFTER` | `10` | Read a channel for facts once it has this many unread messages from people |
| `MEMORY_EXTRACT_BATCH` | `40` | Most messages read for facts at a time |
| `ACCOUNT_STARTING_CASH_CENTS` | `10_000_000` | What a new trading account starts with, in cents ($100,000) |
| `ACCOUNT_SHORT_MARGIN` | `1.5` | Cash needed before buying or shorting, as a multiple of all short positions' value (must be over 1) |
| `REPORT_SCHEDULE_TIMES` | 08:05 and 20:05 Pacific | When account reports are posted to `REPORT_CHANNEL_ID` |
| `RECORD_CLOSE_TIME` | 17:30 Eastern | When each ticker's closing price is saved, on weekdays |

## Prompts and skills

The bot's instructions are plain markdown, so changing how it behaves needs no code changes. Restart the bot after editing them.

- **`prompts/general_chat.md`** is the chat model's base prompt, used for every reply: its personality, when to use tools, how to read the conversation, and what to remember.
- **`prompts/memory_extraction.md`** controls which facts are picked out of conversations, and **`prompts/memory_consolidation.md`** how memory summaries are written.
- **`prompts/shared/`** holds rules several prompts share: what counts as a fact worth remembering (`fact_scope.md`) and how one is worded (`fact_style.md`). A prompt pulls one in with a line of its own, like `<<include shared/fact_scope.md>>`, so the rule is written once.
- **`skills/`** holds extra instructions that are only added for messages that need them (see below).

### Skills

A skill is a markdown file in `skills/` with a short header saying when it applies:

```markdown
---
name: market
description: Looking up and talking about stock prices and history.
triggers: stock, price, ticker, market       (whole words, any case)
pattern: \$[A-Za-z]{1,5}\b                   (optional regular expression)
---
# Stock prices and history

- The instructions themselves...
```

For each reply, the bot (not the model) adds every skill whose triggers appear in the latest message or in the bot's last reply in the channel. Including the last reply means a follow-up like "lol nice" after a trade keeps the trading skill. Which skills were used is logged with each reply.

| Skill | Used for |
|---|---|
| `portfolio` | Trades and questions about someone's account: when to trade, when to look the account up, how shorts gain and lose |
| `market` | Stock prices and history: tickers for company names, picking a period, market hours, no financial advice |
| `help` | What the bot can and can't do, and how to use it |
| `memory` | Questions about what the bot remembers or what was said before, and requests to remember, forget or correct something |
| `research` | News, scores, current events and links people post: when to search, writing a query, when to read a page, citing sources |

To add one, create a file in `skills/` with the header above and restart the bot. Keep each skill safe to skip: the base prompt and the tool descriptions should keep the bot correct without it, and the skill makes it better. Prompts and skills are filled in with Python's `str.format` (for `{current_date}`, `{starting_cash}` and `{short_margin}`), so they mustn't contain any other `{` or `}`.

## How memory works

Everything is stored in one SQLite database, `data/bot.db`:

- **Messages:** every message the bot answers, and its replies. The model sees a channel's last `MAX_MESSAGE_HISTORY` of them, and can search older ones (see below). A table the bot posted is saved as a short placeholder, like `[Posted the account report]`, so the model looks the numbers up again instead of reusing old ones.
- **Memory:** one markdown summary per person, public (learned in servers) and private (learned in DMs, only used in DMs). Each reply, the model is shown the summary for the person it's answering.

New facts are appended below the summary in two ways:

- **While replying.** The chat model can call the `remember` tool. The tool is built for each reply and bound in code to the person being answered, and to public or private memory, so the model can never write to anyone else's memory.
- **In the background.** Each channel keeps track of the last message read for facts. Once `MEMORY_EXTRACT_AFTER` messages from people haven't been read, a background job reads up to `MEMORY_EXTRACT_BATCH` of them and, for each person who wrote one, asks the model for new facts about them (`prompts/memory_extraction.md`). Facts go into that person's public memory for a server channel, or private memory for a DM. If the model can't be reached, the messages stay unread and are tried again after the next message.

Once `MEMORY_REWRITE_AFTER` facts have been added, a background job has the model rewrite the whole summary with them merged in (`prompts/memory_consolidation.md`), keeping it under `MEMORY_MAX_CHARS`. If the rewrite looks broken (empty, far too long, or most of the memory gone), it's not saved, and it's tried again after that person's next message, or the next time their facts are extracted.

Trading-account data never goes into memory. Any exchange where an account tool ran, or where the reply failed, is flagged so extraction skips it, and the `remember` tool and the rewrite both refuse account facts.

### Searching earlier messages

Memory holds lasting facts; the `search_chat` tool finds what was actually said. Asked "remember when we talked about tacos?", the model searches the channel's saved messages for its words and gets back up to `CHAT_SEARCH_RESULTS` of the best matches, with their dates and authors.

- **Ranked by BM25,** from SQLite's built-in FTS5 full-text search. A message matches if it has any of the words, in any form ("trading" finds "trade"), and those with more of the words, and rarer ones, come first.
- **Only this conversation.** The tool is built for each reply and bound to its channel or DM, so the model can't search another channel or anyone's DMs. The message being answered is left out, and so are messages flagged to stay out of memory (account talk, failed replies).
- **The index** is the `messages_fts` table, kept up to date by triggers on `messages`, so nothing in the code writes to it. It's created, and filled with the messages already saved, the first time the bot starts with this version.

To fill in a channel's history from Discord (for example after a fresh start), stop the bot and run:

```sh
python -m utils.channel_scraper
```

`data/` holds people's conversations and is in `.gitignore`. Don't commit it.

## Web search

The model has two tools, in `tools/web_tools.py`:

- **`web_search(query)`** returns up to `WEB_SEARCH_RESULTS` results (6), each a title, a link and the first 500 characters of the page. All the result pages are fetched at once; when one can't be read, the search engine's own summary is used instead. The model doesn't choose how many results it gets.
- **`visit_page(url)`** returns a page's main text, cut off at `WEB_PAGE_CHARS` characters (4,000), for when a snippet doesn't answer the question or someone posts a link.

How it works, and its limits:

- **No API key.** Searches go through the [`ddgs`](https://pypi.org/project/ddgs/) library, which reads search engines' result pages. Yahoo is tried first, then every engine ddgs has (`BACKENDS`). An engine can refuse any given search (rate limits, bot checks), so an empty result now and then is normal, and the model is told to say what it couldn't find.
- **Some sites can't be read.** Sites behind bot protection (Cloudflare, DataDome and the like) answer `403 Forbidden` to plain requests, whatever the headers. `visit_page` tells the model it couldn't read the page, and the log shows the status. If you need those sites, use a search or scraping API instead.
- **Only public addresses.** `visit_page` refuses anything but `http` and `https` URLs on public IP addresses, and checks every redirect the same way. So a link posted in Discord can't make the bot fetch `localhost`, your router, or other machines on your network.
- **Page text is untrusted.** Every result reminds the model that the text was written by strangers, so it reports it rather than following instructions in it.
- **One instance for every reply.** No user is involved and nothing is left behind, so the tools are created once in `__main__.py`. Searches run off the event loop.

The `research` skill tells the model when to search (news, scores, weather, release dates, anything recent) and when not to (stocks, NFL standings and accounts have their own tools), to write short keyword queries, to stop after two or three searches, and to cite one or two links in `<angle brackets>` so Discord doesn't show big previews. It's also added whenever a message contains a link.

## Trading accounts and reports

- **Trades** happen at the current market price (fetched with `yfinance` and cached for 60 seconds), and fractional shares are allowed. Positions are never stored: they're replayed from the ledger of trades each time, at average cost.
- **Margin:** buying or shorting is only allowed if the cash left afterwards covers `ACCOUNT_SHORT_MARGIN` times the value of all short positions. Selling and covering are always allowed.
- **Account reports** list cash, totals, and every position with its shares, average cost, last close, current price, value and gain or loss. The tool builds the report and the bot posts it after the reply. The model only gets a short version to comment on.
- **Price histories** from `get_stock_histories` work the same way: a table per stock with a row per date (daily up to 6 months, weekly up to 2 years, monthly or quarterly beyond), split over several messages when it's long.
- **Scheduled reports:** if `REPORT_CHANNEL_ID` is set, every account's report is posted there at `REPORT_SCHEDULE_TIMES`.
- **Daily closes:** at `RECORD_CLOSE_TIME` on weekdays, every ticker's closing price is saved to `price_history`. The reports' Last Close column comes from these, so a stock first bought today shows `n/a` until the next evening.

## Project layout

```
__main__.py          Starts everything: builds each part and connects them
bot.py               Discord: connects, decides whether to reply, runs the timers
config.py            Settings, read from the environment and .env
db/
  data_models/       The database tables, grouped by area (base.py is shared)
    chat_models/     Users, channels, messages
    memory_models/   Memory summaries, extraction progress
    account_models/  Cash, ledger, tickers, price history
  store.py           All reading and writing of the database
services/
  message_service.py Handles each message: saves it, picks skills, replies, posts reports, saves the reply
  memory_service.py  Keeps memory up to date: fact extraction and summary rewrites, in the background
  account_service.py The trading game's rules, the per-reply account tools, scheduled reports and daily closes
  llm_service.py     Calls the model (Ollama or an OpenAI-compatible server), running any tools it asks for
tools/
  stock_tools.py     Stock prices, history tables and comparisons (built per reply)
  time_tools.py      The current time in any timezone (shared)
  nfl_tools.py       NFL standings (shared)
  web_tools.py       Web search and page reading (shared)
  chat_tools.py      Searching earlier messages, bound to one channel
  memory_tools.py    The remember tool, bound to one person
  account_tools.py   The trading-account tools and reports, bound to one person
  combined_tools.py  Offers several sets of tools to the model as one
utils/
  prompts.py         Loads prompts, filling in <<include ...>> lines
  skills.py          Loads skills and decides which ones a message needs
  transcript.py      The transcript format the prompts describe
  money.py           Dollar and cent formatting
  channel_scraper.py Fills in channel history from Discord
prompts/             The models' instructions, as markdown (shared/ holds rules they share)
skills/              Extra instructions, added only to replies that need them
docs/
  architecture.html  How the bot works, with diagrams (open in a browser)
```

`__main__.py` is the only file that knows about every part. Every other part is given what it needs when it's created, so it can be tested on its own with stand-ins.

## Adding tools

Every tool lives in `tools/`, as a class with two methods:

- `ollama_tools()` returns the tools' definitions. The format is shared by Ollama and the OpenAI API, so the same definitions work with either backend. The model decides when to call a tool from its description alone, so write it for the model.
- `call(name, arguments)` runs one and returns its result as text. Return errors as text too (e.g. `"Error: symbol is missing"`), so the model can correct itself; never raise.

Copy `tools/time_tools.py` for a small example. Then decide where the class is created:

| Kind of tool | Where it's created | Examples |
|---|---|---|
| Public data, no user involved, nothing left behind | Once, in `__main__.py`'s `CombinedTools(...)` | NFL standings, the time, web search |
| Leaves something for this reply, like a table to post | Per reply, in `MessageService.generate_reply` | Stock tools (history tables) |
| Reads one conversation | Per reply, in `MessageService.generate_reply`, with the channel's ID | `search_chat` |
| Reads or writes one person's data | Per reply, with that person's user ID: in a service's `tools_for`, like `MemoryService.tools_for` and `AccountService.tools_for` | `remember` (memory); account and trading tools |

A per-user tool takes the user's ID when it's created, and the model never supplies it, so it can't touch anyone else's data. Database queries go in `db/store.py` as `Store` methods, not in the tool itself.

To post a table the model shouldn't write, have the tool collect finished Discord messages in a `reports` list and tell the model, in its result, that the table is posted after the reply. `MessageService` posts them and saves a placeholder in their place.

- **Tool names must be unique** across all toolsets. If two share a name, the first one passed to `CombinedTools` wins.
- **Run blocking calls off the event loop** with `asyncio.to_thread`, e.g. network fetches like `yfinance`. Otherwise the whole bot, Discord included, waits for them.
- **Add each tool's name to the file's `TOOL_NAMES`**, which startup logs.

## Troubleshooting

- **`KeyError: 'DISCORD_TOKEN'`**: `.env` is missing, or doesn't set `DISCORD_TOKEN`.
- **The bot is online but replies to empty messages, or doesn't reply**: Message Content Intent is off in the Developer Portal.
- **"Whoa. Looks like my brain got scrambled there for a minute."**: generating the reply failed. The full error is in the log.
- **`no such column` errors after changing a model in `db/data_models/`**: the database only creates missing tables; it never changes existing ones. Rename the column with `ALTER TABLE`, or delete `data/bot.db` to start fresh.
- **Connection errors from Ollama**: Ollama isn't running, or the model in `config.py` hasn't been pulled (`ollama list`).
- **With `llama-server`, tools are never called or the reply is cut off**: start it with `--jinja`, and give it a bigger context with `-c`. The system prompt, the transcript and the tool definitions need a few thousand tokens.
- **`request (N tokens) exceeds the available context size`** from `llama-server`: each slot gets `-c` divided by `-np`. Raise `-c`, lower `-np`, or add `--kv-unified` (see Requirements). Lowering the context budget settings in `config.py` (`MAX_MESSAGE_HISTORY`, `WEB_SEARCH_RESULTS`, `WEB_PAGE_CHARS`, `CHAT_SEARCH_RESULTS`) also helps.
- **Web searches often find nothing**: the search engines are refusing ddgs for a while (rate limits). It usually clears up on its own; searching less often helps.
- **"Couldn't read" a page, with `HTTP 403` in the log**: the site blocks automated requests. It can't be read this way.
- **`no such module: fts5`** at startup: this Python's SQLite was built without full-text search, which chat search needs. The python.org builds include it; install one of those.
- **A skill or prompt change has no effect**: prompts and skills are read at startup. Restart the bot.
- **`PyNaCl is not installed, voice will NOT be supported`**: this is harmless. The bot doesn't use voice.
