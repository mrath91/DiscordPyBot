from discord import Message

class Channel:
    def __init__(
        self,
        channel_id: str | None,
        is_dm: bool | False,
        chat_history
    ) -> None:
        
        self.channel_id = channel_id
        self.is_dm = is_dm
        self.chat_history = chat_history
        
    def get_or_create(self, channel_id: str):
        pass
    
    