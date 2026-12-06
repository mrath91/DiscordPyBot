from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from discord import Message

from models.channel import Channel
from models.msg import Msg
from models.user import User
from services.file_service import FileService
from services.llm_service import LLMService

# A function that posts text to the channel and returns the sent message,
# e.g. message.channel.send. The bot passes it in, so this service never
# needs the Discord client itself.
Send = Callable[[str], Awaitable[Message]]


# --- Parsing Discord messages ------------------------------------------------
# The only place discord.py objects are turned into models. The models know
# nothing about Discord, so they can be built and tested with plain values.


def to_msg(message: Message, reply_to: Msg | None = None) -> Msg:
    """
    Converts a Discord Message, from a person or from the bot, into a Msg.

    For the bot's own replies, pass the message it answered as reply_to.
    """
    return Msg(
        author_id=str(message.author.id),
        author_name=message.author.display_name,
        # clean_content turns raw mentions like <@1234> into readable @Name
        content=message.clean_content,
        from_bot=message.author.bot,
        reply_to_id=reply_to.author_id if reply_to else None,
        reply_to_name=reply_to.author_name if reply_to else None,
        discord_id=str(message.id),
        sent_at=message.created_at,
    )


def to_chat_message(msg: Msg) -> dict:
    """
    Converts a Msg into the {"role", "content"} form chat models expect.
    People's messages are prefixed with their name, so in a channel with
    several people the model can tell who said what.
    """
    if msg.from_bot:
        return {"role": "assistant", "content": msg.content}
    return {"role": "user", "content": f"{msg.author_name}: {msg.content}"}


# --- The service -------------------------------------------------------------


class MessageService:
    """
    Handles each message the bot has decided to respond to:

        Lock -> Record -> Reply -> Compact

    Keeps every channel and user in memory, loaded from disk at start, and
    saves each one through FileService whenever it changes.
    """

    def __init__(
        self,
        files: FileService,
        chat_llm: LLMService,
        max_history: int = 8,
        compact_count: int = 4,
    ) -> None:
        self.files = files
        self.chat_llm = chat_llm
        self.max_history = max_history
        self.compact_count = compact_count
        # Everything saved so far, so history and memory survive a restart
        self.users: dict[str, User] = files.load_users()
        self.channels: dict[str, Channel] = files.load_channels()
        # One lock per channel, so messages in a channel are handled one at a
        # time, in order, while different channels don't wait on each other.
        self._locks: dict[str, asyncio.Lock] = {}

    # --- Looking up channels and users ---------------------------------------

    def get_channel(self, channel_id: str, is_dm: bool) -> Channel:
        """
        The stored channel, created the first time it's seen. A new channel
        isn't saved here: handle() saves it once its first message is added.
        """
        if channel_id not in self.channels:
            self.channels[channel_id] = Channel(channel_id, is_dm=is_dm)
        return self.channels[channel_id]

    def get_user(self, user_id: str, username: str, display_name: str) -> User:
        """
        The stored user, with their current names. Created with those names
        the first time they're seen; after that, a name they've moved away
        from is kept in their aliases (see User.update_identity).
        """
        user = self.users.get(user_id)
        if user is None:
            user = User(user_id, username=username, display_name=display_name)
            self.users[user_id] = user
            self.files.save_user(user)
        elif user.update_identity(username, display_name):
            # Only save when a name actually changed: most messages change nothing
            self.files.save_user(user)
        return user

    def _lock_for(self, channel_id: str) -> asyncio.Lock:
        if channel_id not in self._locks:
            self._locks[channel_id] = asyncio.Lock()
        return self._locks[channel_id]

    # --- Handling a message --------------------------------------------------

    async def handle(self, message: Message, send: Send) -> None:
        """
        Records the message, replies with send, and records the reply.

        Everything happens inside the channel's lock, sending included, so
        replies go out in the same order as the messages they answer.
        """
        # A DM has no server, so guild is None
        channel = self.get_channel(str(message.channel.id), is_dm=message.guild is None)
        user = self.get_user(
            str(message.author.id), message.author.name, message.author.display_name
        )

        async with self._lock_for(channel.channel_id):
            try:
                # Record: add their message to the channel's history
                user_msg = to_msg(message)
                channel.add_message(user_msg)

                # Reply
                reply = await self.generate_reply(channel, user)
                sent = await send(reply)

                # Record the bot's reply as Discord actually posted it
                channel.add_message(to_msg(sent, reply_to=user_msg))
            finally:
                # Save even if replying failed, so their message isn't lost.
                # Inside the lock, so the file always ends with the newest state.
                self.files.save_channel(channel)

        # Compact: fold old history into users' memory (not built yet).
        # It goes here, after the lock is released, so the next reply isn't held up.

    async def generate_reply(self, channel: Channel, user: User) -> str:
        """
        The bot's reply to the latest message in the channel, from the chat
        model, given the recent history and what it remembers about the user.
        """
        messages: list[dict] = []

        # Private memory comes from DMs, so it's only used in DMs
        memory = user.get_memory(private=channel.is_dm)
        if memory:
            messages.append({
                "role": "system",
                "content": f"What you remember about {user.name}:\n{memory}",
            })

        messages += [to_chat_message(msg) for msg in channel.recent(self.max_history)]
        return await self.chat_llm.chat(messages)
