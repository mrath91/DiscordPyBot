from discord import Intents, Client, Message

from discordpybot import config, llm
from discordpybot.memory import MemoryManager, User
from discordpybot.parser import parse


# step 0: environment variables are loaded from .env in config.py

# step 1: bot setup
intents: Intents = Intents.default()
intents.message_content = True
client: Client = Client(intents=intents)
memory_manager: MemoryManager = MemoryManager()


# step 2: message functionaltiy - when a message is received, send a response
async def send_message(message: Message, user: User) -> None:
    """
    Asks the model for a reply to the user's conversation, saves the reply
    to their chat history, and sends it to the channel.

    Args:
        message (Message): The original message object from Discord.
        user (User): The sender, whose chat history already ends with
            their new message.

    Returns:
        None
    """
    response = await llm.call_model(messages=user.chat_history, model="qwen3.8")  # Replace with your actual model name
    reply: str = response.message.content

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

    # Record their current username and any new display name (kept in
    # profile.json, separate from chat history)
    user.update_identity(parsed_message["username"], parsed_message["display_name"])

    # Update their chat history with the new message (saved to disk)
    user.add_chat([{"role": "user", "content": parsed_message["content"]}])

    # Generate and send a reply based on their whole conversation
    await send_message(message, user)


def main() -> None:
    client.run(token=config.DISCORD_TOKEN)


if __name__ == "__main__":
    main()