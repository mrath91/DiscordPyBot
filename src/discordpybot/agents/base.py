import re
from pathlib import Path

from discordpybot import llm

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

# Some models (e.g. qwen3) can include their reasoning in <think> tags
_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL)


def load_prompt(name: str) -> str:
    """Reads a system prompt from prompts/<name>.md."""
    return (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8").strip()


class Agent:
    """
    An LLM agent: a model plus a system prompt. Subclasses add a method that
    builds the agent's input (e.g. ChatAgent.reply, MemoryAgent.compact).
    """

    def __init__(self, model: str, system_prompt: str) -> None:
        self.model = model
        self.system_prompt = system_prompt

    async def run(self, messages: list[dict], context: str | None = None) -> str:
        """
        Sends the system prompt and messages to the model and returns its reply text.

        Args:
            messages (list[dict]): {"role", "content"} messages, oldest first.
            context (str | None): Extra information for this call (e.g. what we
                know about the user), added after the system prompt.
        """
        system = self.system_prompt if not context else f"{self.system_prompt}\n\n{context}"
        full = [{"role": "system", "content": system}, *messages]
        response = await llm.call_model(messages=full, model=self.model)
        return _THINK_BLOCK.sub("", response.message.content).strip()
