from __future__ import annotations

from collections.abc import Awaitable, Callable

from discord import Client, Intents, Message

# Sends text to the channel, split into pieces if it exceeds max_message_length and returns the last message sent
Send = Callable[[str], Awaitable[Message]]

# What the bot calls with each message it decides to answer. The bot doesn't
# know what's behind it: __main__.py passes in MessageService.handle.
Handler = Callable[[Message, Send], Awaitable[None]]


def split_message(text: str, max_length: int) -> list[str]:
    """Split a message into chunks that are at most max_length characters long."""
    chunks = []
    while len(text) > max_length:
        cut = text.rfind("\n\n", 0, max_length)
        if cut <= 0:
            cut = text.rfind("\n", 0, max_length)
        if cut <= 0:
            cut = text.rfind(" ", 0, max_length)
        if cut <= 0:
            cut = max_length
        chunks.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    chunks.append(text)
    return [chunk for chunk in chunks if chunk.strip()]


class Bot(Client):
    """
    The Discord side only: connects, decides which messages to answer, and
    hands those to the handler. Doesn't know about models or the service.
    """

    def __init__(self, handler: Handler, channel_ids: set[str], max_message_length: int = 2000) -> None:
        intents = Intents.default()
        # Needed to read what people write; also enable "Message Content Intent"
        # for the bot in the Discord Developer Portal.
        intents.message_content = True
        super().__init__(intents=intents)

        self.handler = handler
        self.channel_ids = channel_ids  # channels where it answers every message
        self.max_message_length = max_message_length

    async def on_ready(self) -> None:
        print(f"Connected as {self.user}")

    def should_respond(self, message: Message) -> bool:
        """Whether the bot should answer this message."""
        # Never answer bots, including itself: two bots could reply to each other forever
        if message.author.bot:
            return False

        # Always answer in DMs (a DM has no server, so guild is None)
        if message.guild is None:
            return True

        # Answer when mentioned, or anything in a channel set up for the bot
        return self.user.mentioned_in(message) or str(message.channel.id) in self.channel_ids

    async def on_message(self, message: Message) -> None:
        if not self.should_respond(message):
            return

        async def send(text: str) -> Message:
            chunks = split_message(text, self.max_message_length) or ["I didn't have anything to say."]
            for chunk in chunks:
                last_message = await message.channel.send(chunk)
            return last_message
    
        # Show "Bot is typing..." until the reply has been sent
        async with message.channel.typing():
            await self.handler(message, send)
