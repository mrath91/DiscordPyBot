from __future__ import annotations

import asyncio
import traceback
from collections.abc import Awaitable, Callable, Coroutine

from discord import Message

from models.channel import Channel
from models.msg import Msg
from models.user import User
from services.file_service import FileService
from services.llm_service import LLMService
from services.memory_service import MemoryService
from utils.transcript import format_transcript
from db.store import Store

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


def strip_speaker_prefix(reply: str, names: set[str]) -> str:
    """
    Removes a "Name:", "Bot:" or "Bot (to Name):" the model sometimes starts
    its reply with, copying the transcript format. Only names from the
    conversation count, so a reply like "Note: ..." or a link is left alone.
    """
    reply = reply.strip()
    speaker, colon, rest = reply.partition(":")
    speaker = speaker.strip()
    is_speaker = speaker in names or speaker == "Bot" or (
        speaker.startswith("Bot (to ") and speaker.endswith(")")
    )
    return rest.strip() if colon and is_speaker else reply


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
        store: Store,
        chat_llm: LLMService,
        chat_prompt: str,
        memory: MemoryService,
        max_history: int = 8,
        compact_count: int = 4,
    ) -> None:
        
        if not 0 < compact_count <= max_history:
            raise ValueError(
                f"compact_count ({compact_count}) must be between 1 and max_history ({max_history})"
            )
        self.files = files
        self.store = store
        self.chat_llm = chat_llm
        self.chat_prompt = chat_prompt      # instructions for the chat model (prompts/general_chat.md)
        self.memory = memory
        self.max_history = max_history          # compact once a channel has more messages than this
        self.compact_count = compact_count      # how many of the oldest messages to compact at once
        # Everything saved so far, so history and memory survive a restart
        self.users: dict[str, User] = files.load_users()
        self.channels: dict[str, Channel] = files.load_channels()
        # One lock per channel, so messages in a channel are handled one at a
        # time, in order, while different channels don't wait on each other.
        self._locks: dict[str, asyncio.Lock] = {}
        # One lock per user, so two channels can't update the same person's
        # memory at once (each would start from the old memory, and the
        # second save would wipe out the first).
        self._user_locks: dict[str, asyncio.Lock] = {}
        # Channels being compacted right now, so a channel is never compacted twice at once
        self._compacting: set[str] = set()
        # Compactions running in the background. asyncio only keeps weak
        # references to tasks, so they're held here until they finish.
        self._background_tasks: set[asyncio.Task] = set()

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

    def _user_lock_for(self, user_id: str) -> asyncio.Lock:
        if user_id not in self._user_locks:
            self._user_locks[user_id] = asyncio.Lock()
        return self._user_locks[user_id]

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

        # TODO: For future db swap-over - record the channel to the database
        db_channel = self.store.get_or_create_channel(
            channel_id = message.channel.id,
            is_dm = message.guild is None,
            guild_id = message.guild.id if message.guild else None,
            channel_name = getattr(message.channel, "name", None),
        )

        # TODO: For future db swap-over - record the user to the database
        db_user = self.store.get_or_create_user(
            user_id = message.author.id,
            username = message.author.name,
            display_name = message.author.display_name,
        )

        # TODO: For future db swap-over - record the message to the database
        db_message = self.store.add_message(
            discord_id = message.id,
            channel_id = db_channel.channel_id,
            author_id = db_user.user_id,
            author_name = message.author.display_name,
            content = message.clean_content,
            sent_at = message.created_at,
        )

        # TODO: use db to get max history
        db_message_history = self.store.recent_messages(channel_id=db_channel.channel_id, limit=self.max_history)

        async with self._lock_for(channel.channel_id):
            try:
                # Record: add their message to the channel's history
                user_msg = to_msg(message)
                channel.add_message(user_msg)

                # Reply
                reply = await self.generate_reply(channel, user)
                sent = await send(reply)


                # # TODO - NEW REPLY
                # reply = await self.generate_reply(channel, user)
                # sent = await send(reply)


                # Record the bot's full reply
                bot_msg = to_msg(sent, reply_to=user_msg)
                bot_msg.content = reply
                channel.add_message(bot_msg)

                db_bot = self.store.get_or_create_user(
                    user_id=sent.author.id,
                    username=sent.author.name,
                    display_name=sent.author.display_name,
                )

                # TODO: For future db swap-over - record the bot's reply to the database
                db_bot_message = self.store.add_message(
                    discord_id=sent.id,
                    channel_id=db_channel.channel_id,
                    author_id=db_bot.user_id,
                    author_name=sent.author.display_name,
                    content=reply,                      # the full reply, not just the last chunk
                    from_bot=True,
                    reply_to_id=db_user.user_id,
                    sent_at=sent.created_at,
)
            finally:
                # Save even if replying failed, so their message isn't lost.
                # Inside the lock, so the file always ends with the newest state.
                self.files.save_channel(channel)

        # Compact: once the history is too long, fold the oldest messages into
        # the memory of the people who wrote them. In the background, after
        # the lock is released: the bot shows "typing" until handle() returns,
        # and the next message in this channel shouldn't wait for it either.
        if (
            len(channel.chat_history) > self.max_history
            and channel.channel_id not in self._compacting
        ):
            # Marked here, not inside the task, so a message arriving before
            # the task starts can't start a second compaction of this channel
            self._compacting.add(channel.channel_id)
            self._run_in_background(self.compact_channel(channel))

    async def generate_reply(self, channel: Channel, user: User) -> str:
        """
        The bot's reply to the latest message in the channel, from the chat
        model, given the recent history and what it remembers about the user.

        The model gets its instructions plus the memory as the system message,
        and the history as one transcript (the format the prompt describes),
        which keeps it clear who said what in a busy channel.
        """
        instructions = self.chat_prompt

        # Private memory comes from DMs, so it's only used in DMs
        memory = user.get_memory(private=channel.is_dm)
        if memory:
            instructions += f"\n\n# What you remember about {user.name}\n{memory}"

        # The newest message is shown on its own and named as the one to
        # answer; otherwise the model may answer an earlier message again.
        *earlier, latest = channel.recent(self.max_history)
        request = ""
        if earlier:
            request += f"Conversation so far:\n{format_transcript(earlier)}\n\n"
        request += (
            f"Latest message, from {latest.author_name}:\n{latest.content}\n\n"
            f"Write your reply to {latest.author_name}."
        )

        reply = await self.chat_llm.chat([
            {"role": "system", "content": instructions},
            {"role": "user", "content": request},
        ])
        names = {msg.author_name for msg in earlier + [latest] if not msg.from_bot}
        return strip_speaker_prefix(reply, names)

    # --- Compacting history into memory ---------------------------------------

    async def compact_channel(self, channel: Channel) -> None:
        """
        Folds the channel's oldest compact_count messages into the memory of
        each person who wrote one (private memory for DMs, public otherwise),
        then removes those messages from the history.

        Nothing is removed until the new memory is saved: if summarizing
        fails, the history is untouched and compaction simply runs again
        after the next message.
        """
        try:
            # 1. Copy the oldest messages. The history isn't changed yet, and new
            #    messages only ever go on the end, so these stay at the front.
            batch = channel.chat_history[: self.compact_count]
            private = channel.is_dm

            # Everyone (not the bot) who wrote a message in the batch
            author_ids = {msg.author_id for msg in batch if not msg.from_bot}
            people = [self.users[uid] for uid in author_ids if uid in self.users]

            # 2. Summarize for each person at once, each saved as soon as it's done
            await asyncio.gather(
                *(self._update_memory(user, batch, private) for user in people)
            )

            # 3. Only now remove the batch, and save the shorter history
            async with self._lock_for(channel.channel_id):
                channel.remove_messages(len(batch))
                self.files.save_channel(channel)
        finally:
            self._compacting.discard(channel.channel_id)

    async def _update_memory(self, user: User, batch: list[Msg], private: bool) -> None:
        """Summarizes the batch into the user's memory and saves it."""
        # Held across the model call, so the memory it starts from is still
        # current when the result is saved
        async with self._user_lock_for(user.user_id):
            new_memory = await self.memory.update_memory(user, batch, private)
            user.set_memory(new_memory, private=private)
            self.files.save_user(user)

    # --- Background jobs -----------------------------------------------------

    def _run_in_background(self, job: Coroutine) -> None:
        """Starts a job without waiting for it; any error it raises is printed."""
        task = asyncio.create_task(job)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_task_done)

    def _background_task_done(self, task: asyncio.Task) -> None:
        self._background_tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            print("Background task failed:")
            traceback.print_exception(task.exception())
