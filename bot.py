from chat_service import ChatService

class Bot(Client):
    def init(self):
        intents = Intents.default()
        intents.message_content = True
        super().init(intents=intents)

    async def on_ready(self):
        print(f"Connected as {self.user}")

    async def on_message(self, message: Message) -> None:
        # Ignore the bot's own messages
        if message.author == self.user:
            return
            
        await send_message(message)
        
    async def send_message(message: Message, convo: Conversation, user: User) -> None:
        async with message.channel.typing():
            reply: str = await chat_agent.reply(convo, speaker=user)

        # Save the bot's reply so the next message has the full conversation
        convo.add_bot_message(reply, reply_to=user)

        # Send the response back to the user
        await message.channel.send(reply)