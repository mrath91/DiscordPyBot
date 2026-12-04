from discord import Message


def parse(message: Message) -> dict:
    """
    Parses the given message and returns a dictionary containing its components.

    Args:
        message (Message): The message to parse.

    Returns:
        dict: A dictionary containing the parsed message components.
    """

    parsed_message = {
        "content": message.content,
        "username": str(message.author.name),             # unique handle, e.g. "miles_99"
        "display_name": str(message.author.display_name), # name shown in chat (server nickname if set)
        "author": str(message.author.id),
        "channel": message.channel,
        "timestamp": message.created_at,
    }

    return parsed_message
