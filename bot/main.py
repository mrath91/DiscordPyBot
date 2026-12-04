from typing import Final
import sys
from pathlib import Path

# Make the project root importable so this file works both as
# `python bot/main.py` (VS Code Run button) and `python -m bot.main`.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import llm.llm as llm
# import mcp_server.main
# import message_parser.main

from dotenv import load_dotenv
from discord import Intents, Client, Message
import requests
import os


# step 0: load environment variables
load_dotenv()
TOKEN: Final[str] = os.getenv("DISCORD_TOKEN")

# step 1: bot setup
intents: Intents = Intents.default()
intents.message_content = True
client: Client = Client(intents=intents)


# step 2: message functionaltiy - when a message is received, send a response
async def send_message(message: Message, user_message: str, context) -> None:
    """
    Sends a message to the user based on their input and context.

    Args:
        message (Message): The original message object from Discord.
        user_message (str): The content of the user's message.
        context: Additional context for generating a response.

    Returns:
        None
    """
    # Here you would implement the logic to generate a response based on user_message and context
    # response = f"Received your message: {user_message}. Context: {context}"
    response = llm.call_model(prompt=user_message, model="llama3.3")  # Replace with your actual model name
    
    # Send the response back to the user
    await message.channel.send(response.message["content"])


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

    # Get the user's message and data
    username: str = message.author
    user_message: str = message.content
    channel: str = message.channel

    # Define any context you want to pass to the send_message function
    context = "This is some context for generating a response."

    # Call the send_message function to handle the user's message
    await send_message(message, user_message, context)


def main() -> None:
    client.run(token=TOKEN)


if __name__ == "__main__":
    main()