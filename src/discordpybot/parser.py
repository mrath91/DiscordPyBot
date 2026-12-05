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
        # clean_content turns raw mentions like <@1234> into readable @Name
        "content": message.clean_content,
        "username": str(message.author.name),             # unique handle
        "display_name": str(message.author.display_name), # name shown in chat (server nickname if set)
        "author": str(message.author.id),
        "channel": message.channel,
        "channel_id": str(message.channel.id),
        "is_dm": message.guild is None,                   # DMs have no server
        "timestamp": message.created_at,
    }

    return parsed_message
