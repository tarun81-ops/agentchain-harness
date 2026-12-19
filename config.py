"""One shared config. Baseline and harness read the same values; nothing else sets limits."""
import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    api_key: str | None
    base_url: str
    model: str
    temperature: float
    seed: int | None
    max_steps: int           # max LLM calls per run (every call counts, harness-internal ones too)
    max_tokens: int          # max output tokens per LLM call
    max_context_tokens: int  # context window cap applied to every request


def load() -> Config:
    load_dotenv()
    seed = os.getenv("LLM_SEED", "")  # empty = not sent; Gemini rejects the seed parameter
    return Config(
        api_key=os.getenv("LLM_API_KEY"),
        base_url=os.getenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"),
        model=os.getenv("LLM_MODEL", "gemini-3.5-flash-lite"),
        temperature=float(os.getenv("LLM_TEMPERATURE", "0")),
        seed=int(seed) if seed else None,
        max_steps=int(os.getenv("MAX_STEPS", "30")),
        max_tokens=int(os.getenv("MAX_TOKENS", "1024")),
        max_context_tokens=int(os.getenv("MAX_CONTEXT_TOKENS", "6000")),
    )
