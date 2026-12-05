from ollama import AsyncClient, ChatResponse

# One shared async client, so the bot can keep handling other Discord
# messages while it waits for the model.
client = AsyncClient()


async def call_model(messages: list[dict], model: str) -> ChatResponse:
    """
    Calls the Ollama model with a conversation and returns the response.

    Args:
        messages (list[dict]): The conversation so far, oldest first, as
            {"role": "user" | "assistant" | "system", "content": "..."} dicts.
        model (str): The name of the model to use.

    Returns:
        ChatResponse: The response from the model. The reply text is
            response.message.content.
    """
    response = await client.chat(model=model, messages=messages, think=False, options={"num_gpu": 99, "num_ctx": 16384})
    return response
