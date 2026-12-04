import asyncio
import traceback
from collections.abc import Coroutine

from discord import Intents, Client, Message

from discordpybot import config
from discordpybot.agents import ChatAgent, MemoryAgent
from discordpybot.memory import MemoryManager, User
from discordpybot.parser import parse


# step 0: environment variables are loaded from .env in config.py

# step 1: bot setup
intents: Intents = Intents.default()
intents.message_content = True
client: Client = Client(intents=intents)
memory_manager: MemoryManager = MemoryManager()
chat_agent: ChatAgent = ChatAgent()
memory_agent: MemoryAgent = MemoryAgent()

# Background jobs (e.g. memory updates) that are still running. asyncio only
# keeps weak references to tasks, so we hold them here until they finish.
_background_tasks: set[asyncio.Task] = set()


def run_in_background(job: Coroutine) -> None:
    """Starts a job without waiting for it, printing any error it raises."""
    task = asyncio.create_task(job)
    _background_tasks.add(task)
    task.add_done_callback(_background_task_done)


def _background_task_done(task: asyncio.Task) -> None:
    _background_tasks.discard(task)
    if not task.cancelled() and task.exception() is not None:
        print("Background task failed:")
        traceback.print_exception(task.exception())


# step 2: message functionality - when a message is received, send a response
async def send_message(message: Message, user: User) -> None:
    """
    Asks the chat agent for a reply to the user's conversation, saves the
    reply to their chat history, and sends it to the channel.

    Args:
        message (Message): The original message object from Discord.
        user (User): The sender, whose chat history already ends with
            their new message.

    Returns:
        None
    """
    reply: str = await chat_agent.reply(user)

    # Save the bot's reply so the next message has the full conversation
    user.add_chat([{"role": "assistant", "content": reply}])

    # Send the response back to the user
    await message.channel.send(reply)


# step 3: startup of bot
@client.event
async def on_ready() -> None:
    print(f'{client.user} has connected to Discord!')


# step 4: message handling
@client.event
async def on_message(message: Message) -> None:
    # Ignore messages sent by the bot itself
    if message.author == client.user:
        return

    # Parse the message using the message parser
    parsed_message: dict = parse(message)

    # Get the sender from memory. get_user handles both cases:
    # - known user: returns them (loading their files the first time)
    # - new user: creates them and writes their data/users/<id>/ files
    user: User = memory_manager.get_user(parsed_message["author"])

    # Handle one message per user at a time, so quick messages from the same
    # person get replies in order, each seeing the previous ones.
    async with memory_manager.lock(user.user):
        # Record their current username and any new display name (kept in
        # profile.json, separate from chat history)
        user.update_identity(parsed_message["username"], parsed_message["display_name"])

        # Update their chat history with the new message (saved to disk)
        user.add_chat([{"role": "user", "content": parsed_message["content"]}])

        # Generate and send a reply based on their memory and conversation
        await send_message(message, user)

    # step 5: once history is long, fold the oldest messages into memory.md.
    # Runs in the background so the next reply isn't delayed by it.
    if user.needs_compaction:
        run_in_background(memory_agent.compact(user))


def main() -> None:
    client.run(token=config.DISCORD_TOKEN)


if __name__ == "__main__":
    main()
