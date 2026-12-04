from ollama import ChatResponse, chat

def call_model(prompt: str, model: str) -> ChatResponse:
    """
    Calls the Ollama model with the given prompt and returns the response.

    Args:
        prompt (str): The input prompt to send to the model.
        model (str): The name of the model to use.

    Returns:
        ChatResponse: The response from the model.
    """
    response = chat(model=model, messages=[{"role": "user", "content": prompt}])
    return response