from __future__ import annotations

from models.msg import Msg


def format_transcript(messages: list[Msg], person_id: str | None = None) -> str:
    """
    The messages as a plain transcript, one line each, in the format the
    prompts describe:

        Alice: ...              a person
        Bot (to Alice): ...     the bot, and who it was answering

    If person_id is given, that person's lines are marked, for prompts that
    are about one person (memory):

        Alice (this person): ...
    """
    lines = []
    for msg in messages:
        if msg.from_bot:
            speaker = f"Bot (to {msg.reply_to_name})" if msg.reply_to_name else "Bot"
        elif person_id is not None and msg.author_id == person_id:
            speaker = f"{msg.author_name} (this person)"
        else:
            speaker = msg.author_name
        lines.append(f"{speaker}: {msg.content}")
    return "\n".join(lines)

def format_db_transcript(messages: list[Msg], person_id: str | None = None) -> str:
    """
    The messages as a plain transcript, one line each, in the format the
    prompts describe, but using the database's message history.

    If person_id is given, that person's lines are marked, for prompts that
    are about one person (memory):

        Alice (this person): ...
    """
    lines = []
    for msg in messages:
        if msg.from_bot:
            speaker = f"Bot (to {msg.reply_to_name})" if msg.reply_to_name else "Bot"
        elif person_id is not None and msg.author_id == person_id:
            speaker = f"{msg.author_name} (this person)"
        else:
            speaker = msg.author_name
        lines.append(f"{speaker}: {msg.content}")
    return "\n".join(lines)