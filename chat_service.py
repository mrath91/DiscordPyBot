from discord import Message
from 

class ChatService:
    # Lock -> Record -> Reply -> Compact
    def __init__(self) -> None:
        self.should_reply = False
        self.lock = None
        
    def handle_message(self, message: Message):
        content = message.clean_content
        username = str(message.author.name)
        display_name = str(message.author.display_name)
        author = str(message.author.id)
        channel = message.channel
        channel_id = str(message.channel.id)
        is_dm = message.guild is None
        timestamp = message.created_at
        
        return content