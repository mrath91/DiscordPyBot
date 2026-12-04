from discord import Message
from pathlib import Path
from llm.user import User
from llm.memory_manager import MemoryManager

class MessageParser:
    def __init__(self) -> None:
        pass

    def parse(self, message: Message) -> dict:
        """
        Parses the given message and returns a dictionary containing its components.

        Args:
            message (Message): The message to parse.

        Returns:
            dict: A dictionary containing the parsed message components.
        """

        parsed_message = {
            "content": message.content,
            "author": str(message.author.id),  # str: MemoryManager keys users by string ID
            "channel": message.channel,
            "timestamp": message.created_at,
        }

        return parsed_message