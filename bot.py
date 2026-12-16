from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
import asyncio
from datetime import time

from discord import Client, Intents, Message
from discord.abc import Messageable
from discord.ext import tasks

log = logging.getLogger(__name__)


# Sends text to the channel, split into pieces if it exceeds max_message_length and returns the last message sent
Send = Callable[[str], Awaitable[Message]]

# What the bot calls with each message it decides to answer. The bot doesn't
# know what's behind it: __main__.py passes in MessageService.handle.
Handler = Callable[[Message, Send], Awaitable[None]]

# Returns (user_id, report_chunks) for every account. The bot doesn't know
# where the reports come from; it only posts them.
ReportSource = Callable[[], Awaitable[list[tuple[int, list[str]]]]]

# A job the bot runs on a schedule without posting anything, e.g. saving the
# day's closing prices. The bot only decides when; the job knows what to do.
ScheduledJob = Callable[[], Awaitable[None]]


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
    Optionally posts scheduled account reports from report_source, and runs
    close_recorder once a day at close_time.
    """

    def __init__(
        self,
        handler: Handler,
        channel_ids: set[str],
        max_message_length: int = 2000,
        report_source: ReportSource | None = None,
        report_channel_id: str | None = None,
        report_times: list[time] | None = None,
        close_recorder: ScheduledJob | None = None,
        close_time: time | None = None,
    ) -> None:
        intents = Intents.default()
        # Needed to read what people write; also enable "Message Content Intent"
        # for the bot in the Discord Developer Portal.
        intents.message_content = True
        super().__init__(intents=intents)

        self.handler = handler
        self.channel_ids = channel_ids  # channels where it answers every message
        self.max_message_length = max_message_length

        # Scheduled reports: off unless a source, a channel and times are all given
        self.report_source = report_source
        self.report_channel_id = report_channel_id
        self.report_times = report_times or []
        if self.report_times:
            # The decorator's time is a placeholder: the real times are only known here
            self.post_reports.change_interval(time=self.report_times)

        # Daily closing prices: off unless both a job and a time are given
        self.close_recorder = close_recorder
        self.close_time = close_time
        if self.close_time:
            self.record_closes.change_interval(time=self.close_time)

    async def setup_hook(self) -> None:
        # Runs once before connecting; on_ready runs again on every reconnect,
        # and starting a loop that's already running raises
        if self.report_source and self.report_channel_id and self.report_times:
            self.post_reports.start()
            # %Z is empty for a time of day, so the timezone is named separately
            log.info("Account reports scheduled at %s (%s)",
                     ", ".join(t.strftime("%H:%M") for t in self.report_times),
                     self.report_times[0].tzinfo)
        else:
            log.info("Account reports are off: no report channel set")

        if self.close_recorder and self.close_time:
            self.record_closes.start()
            log.info("Closing prices recorded daily at %s (%s)",
                     self.close_time.strftime("%H:%M"), self.close_time.tzinfo)

    async def close(self) -> None:
        # Stop the loops first so they can't fire while the connection is closing
        self.post_reports.cancel()
        self.record_closes.cancel()
        await super().close()

    async def on_ready(self) -> None:
        log.info("Connected as %s", self.user)

    async def send_split(self, channel: Messageable, text: str) -> Message:
        """Send text to a channel in pieces of at most max_message_length; returns the last message."""
        chunks = split_message(text, self.max_message_length) or ["I didn't have anything to say."]
        for chunk in chunks:
            last_message = await channel.send(chunk)
        return last_message

    @tasks.loop(time=time(8))  # placeholder; replaced in __init__
    async def post_reports(self) -> None:
        """Post each person's account report to the report channel."""
        channel_id = int(self.report_channel_id)
        # get_channel only checks the cache; fetch asks Discord if it's not there
        channel = self.get_channel(channel_id) or await self.fetch_channel(channel_id)

        try:
            reports = await self.report_source()
        except Exception:
            log.exception("Couldn't build the account reports")
            return

        for user_id, chunks in reports:
            # One person's failure shouldn't stop everyone else's report
            try:
                display_name = self.get_user(user_id).display_name if self.get_user(user_id) else str(user_id)
                await channel.send(f"{display_name}'s account report:")
                for chunk in chunks:
                    await self.send_split(channel, chunk)
            except Exception:
                log.exception("Couldn't post the account report for user %s", user_id)
                
            # Modest sleep timer to not overwhelm Discord message limits
            await asyncio.sleep(1)

    @post_reports.before_loop
    async def _before_post_reports(self) -> None:
        await self.wait_until_ready()

    @post_reports.error
    async def _post_reports_error(self, error: BaseException) -> None:
        # Anything that escapes the loop body (e.g. the channel can't be found)
        # would otherwise stop the loop silently and for good
        log.error("Scheduled account reports stopped", exc_info=error)

    @tasks.loop(time=time(16))  # placeholder; replaced in __init__
    async def record_closes(self) -> None:
        """Run the daily closing-price job. Nothing is posted to Discord."""
        # Caught here, so one bad day is logged and tomorrow's run still happens
        try:
            await self.close_recorder()
        except Exception:
            log.exception("Couldn't record closing prices")

    @record_closes.error
    async def _record_closes_error(self, error: BaseException) -> None:
        log.error("Daily closing-price recording stopped", exc_info=error)

    def should_respond(self, message: Message) -> bool:
        """Whether the bot should answer this message."""
        # Never answer bots, including itself: two bots could reply to each other forever
        if message.author.bot:
            return False

        # Always answer in DMs (a DM has no server, so guild is None)
        if message.guild is None:
            return True

        if message.clean_content.startswith("!"):
            # Commands are handled by the bot framework, not the handler
            return False

        # Answer when mentioned, or anything in a channel set up for the bot
        return self.user.mentioned_in(message) or str(message.channel.id) in self.channel_ids

    async def on_message(self, message: Message) -> None:
        if not self.should_respond(message):
            return

        async def send(text: str) -> Message:
            return await self.send_split(message.channel, text)

        await self.handler(message, send)
