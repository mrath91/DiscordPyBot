from __future__ import annotations

from collections.abc import Awaitable, Callable

from discord import Client, Intents, Message

# Posts text to a channel and returns the sent message (message.channel.send).
Send = Callable[[str], Awaitable[Message]]

# What the bot calls with each message it decides to answer. The bot doesn't
# know what's behind it: __main__.py passes in MessageService.handle.
Handler = Callable[[Message, Send], Awaitable[None]]


class Bot(Client):
    """
    The Discord side only: connects, decides which messages to answer, and
    hands those to the handler. Doesn't know about models or the service.
    """

    def __init__(self, handler: Handler, channel_ids: set[str]) -> None:
        intents = Intents.default()
        # Needed to read what people write; also enable "Message Content Intent"
        # for the bot in the Discord Developer Portal.
        intents.message_content = True
        super().__init__(intents=intents)

        self.handler = handler
        self.channel_ids = channel_ids  # channels where it answers every message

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

        # Show "Bot is typing..." until the reply has been sent
        async with message.channel.typing():
            await self.handler(message, message.channel.send)
