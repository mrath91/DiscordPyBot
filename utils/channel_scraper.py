"""
Fills the database with the recent history of every channel the bot can see.
Run it on its own, while the bot is stopped, from the project folder:

    python -m utils.channel_scraper

It logs in with the bot's token, saves the messages, then disconnects.
"""
from __future__ import annotations

import asyncio

import discord
from discord import Client, Intents

import config
from db.store import Store, create_db_engine

# How many messages to fetch from each channel, newest first
HISTORY_LIMIT = 100


class Scraper(Client):
    """A one-off Discord client: it scrapes once it's connected, then disconnects."""

    def __init__(self, store: Store, limit: int) -> None:
        intents = Intents.default()
        # Without this, message.content comes back empty
        intents.message_content = True
        super().__init__(intents=intents)

        self.store = store
        self.limit = limit

    async def on_ready(self) -> None:
        print(f"Connected as {self.user}")
        try:
            await self.scrape()
        finally:
            # Ends client.start() in run(), even if scraping failed
            await self.close()

    async def scrape(self) -> None:
        for guild in self.guilds:
            # text_channels only: categories and forums have no message history
            for channel in guild.text_channels:
                # Reading a channel the bot can't read raises Forbidden and
                # would stop the whole run, so skip those
                if not channel.permissions_for(guild.me).read_message_history:
                    print(f"Skipped #{channel.name} ({guild.name}): no permission")
                    continue

                db_channel = self.store.get_or_create_channel(
                    channel_id=channel.id,
                    is_dm=False,            # guild channels are never DMs
                    guild_id=guild.id,
                    channel_name=channel.name,
                )

                saved = 0
                async for message in channel.history(limit=self.limit):
                    # Already in the database (an earlier run, or the bot saved it)
                    if self.store.get_message(message.id) is not None:
                        continue

                    db_user = self.store.get_or_create_user(
                        user_id=message.author.id,
                        username=message.author.name,
                        display_name=message.author.display_name,
                    )
                    self.store.add_message(
                        discord_id=message.id,
                        channel_id=db_channel.channel_id,
                        author_id=db_user.user_id,
                        author_name=message.author.display_name,
                        content=message.clean_content,
                        from_bot=message.author == self.user,
                        sent_at=message.created_at,
                    )
                    saved += 1

                print(f"#{channel.name} ({guild.name}): saved {saved} new messages")


async def run() -> None:
    engine = create_db_engine(config.DATABASE_PATH)
    try:
        store = Store(engine)
        async with Scraper(store, HISTORY_LIMIT) as scraper:
            await scraper.start(config.DISCORD_TOKEN)
    finally:
        engine.dispose()


def main() -> None:
    discord.utils.setup_logging()
    asyncio.run(run())


if __name__ == "__main__":
    main()
