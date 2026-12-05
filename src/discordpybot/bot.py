import asyncio
import traceback
from collections.abc import Coroutine

from discord import Intents, Client, Message

from discordpybot import config
from discordpybot.agents import ChatAgent, MemoryAgent
from discordpybot.memory import Conversation, Memory, User
from discordpybot.parser import parse


# step 0: environment variables are loaded from .env in config.py

# step 1: bot setup
intents: Intents = Intents.default()
intents.message_content = True
client: Client = Client(intents=intents)
memory_manager: Memory = Memory()
chat_agent: ChatAgent = ChatAgent()
memory_agent: MemoryAgent = MemoryAgent()

# Background jobs (e.g. memory updates) that are still running. asyncio only
# keeps weak references to tasks, so we hold them here until they finish.
_background_tasks: set[asyncio.Task] = set()


def should_respond(message: Message) -> bool:
    # Ignore messages sent by the bot itself
    if message.author.bot:
        return False

    # Always respond in direct messages (DMs have no server, so guild is None)
    if message.guild is None:
        return True

    # Respond if the bot is mentioned in the message
    if client.user.mentioned_in(message):
        return True

    # Respond if the message is in a channel that is explicitly allowed in the configuration
    if str(message.channel.id) in config.CHANNEL_IDS:
        return True

    return False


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
async def send_message(message: Message, convo: Conversation, user: User) -> None:
    """
    Asks the chat agent for a reply to the conversation, saves the reply to
    the channel's history, and sends it to the channel.

    Args:
        message (Message): The original message object from Discord.
        convo (Conversation): The channel or DM, whose history already ends
            with the user's new message.
        user (User): The person who sent the message.

    Returns:
        None
    """
    async with message.channel.typing():
        reply: str = await chat_agent.reply(convo, speaker=user)

    # Save the bot's reply so the next message has the full conversation
    convo.add_bot_message(reply, reply_to=user)

    # Send the response back to the user
    await message.channel.send(reply)


# step 3: startup of bot
@client.event
async def on_ready() -> None:
    print(f'{client.user} has connected to Discord!')


# step 4: message handling
@client.event
async def on_message(message: Message) -> None:
    # Ignore messages the bot should not respond to
    if not should_respond(message):
        return

    # Parse the message using the message parser
    parsed_message: dict = parse(message)

    # The sender (a person, data/users/<id>/) and the conversation they're in
    # (a channel or DM, data/channels/<id>/). Both are created on first use.
    user: User = memory_manager.get_user(parsed_message["author"])
    convo: Conversation = memory_manager.get_conversation(
        parsed_message["channel_id"], is_dm=parsed_message["is_dm"]
    )

    # Handle one message per channel at a time, so replies happen in order
    # and each one sees the messages before it.
    async with memory_manager.channel_lock(convo.channel_id):
        # Record their current username and any new display name (profile.json)
        user.update_identity(parsed_message["username"], parsed_message["display_name"])

        # Add their message to the channel's history (saved to disk)
        convo.add_user_message(user, parsed_message["content"])

        # Generate and send a reply based on the conversation and their memory
        await send_message(message, convo, user)

    # step 5: once the channel's history is long, fold the oldest messages into
    # the memory of everyone who spoke in them (private.md for DMs, memory.md
    # otherwise). Runs in the background so the next reply isn't delayed by it.
    if convo.needs_compaction:
        run_in_background(memory_agent.compact(convo, memory_manager))


def main() -> None:
    client.run(token=config.DISCORD_TOKEN)


if __name__ == "__main__":
    main()
    
# Rework in progress below - this will replace main code when ready    
class Bot(Client):
    def init(self):
        intents = Intents.default()
        intents.message_content = True
        super().init(intents=intents)

    async def on_ready(self):
        print(f"Connected as {self.user}")

    async def on_message(self, message: Message) -> None:
        # Ignore the bot's own messages
        if message.author == self.user:
            return
            
        await send_message(message)
        
    async def send_message(message: Message, convo: Conversation, user: User) -> None:
        async with message.channel.typing():
            reply: str = await chat_agent.reply(convo, speaker=user)

        # Save the bot's reply so the next message has the full conversation
        convo.add_bot_message(reply, reply_to=user)

        # Send the response back to the user
        await message.channel.send(reply)
            
