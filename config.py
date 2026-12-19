"""One shared config. Baseline and harness read the same values; nothing else sets limits.
The model is fixed: NVIDIA Nemotron 3 Ultra. Credentials and settings come from the environment (.env)."""
import os
from dataclasses import dataclass

from dotenv import load_dotenv

MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
EFFORTS = ("none", "medium", "high")


@dataclass(frozen=True)
class Config:
    api_key: str | None
    base_url: str
    model: str
    temperature: float       # NVIDIA's API accepts 0 < t <= 1
    top_p: float
    seed: int | None
    reasoning_effort: str    # none | medium | high (Nemotron's thinking mode)
    max_steps: int           # max LLM calls per run (every call counts, harness-internal ones too)
    max_tokens: int          # max output tokens per LLM call, reasoning tokens included
    max_context_tokens: int  # context window cap applied to every request
    timeout: float = 120.0   # seconds per LLM request
    max_wall_s: float = 0    # whole-run wall clock limit; 0 = none
    max_total_tokens: int = 0  # input + output tokens across the run; 0 = none
    max_tool_calls: int = 0  # tool executions per run; 0 = none


def load() -> Config:
    load_dotenv()
    seed = os.getenv("NEMOTRON_SEED", "42")
    cfg = Config(
        api_key=os.getenv("NVIDIA_API_KEY"),
        # a self-hosted Nemotron 3 Ultra NIM can be used instead of NVIDIA's hosted API; the model stays the same
        base_url=os.getenv("NVIDIA_BASE_URL", NVIDIA_BASE_URL),
        model=MODEL,
        temperature=float(os.getenv("NEMOTRON_TEMPERATURE", "1.0")),
        top_p=float(os.getenv("NEMOTRON_TOP_P", "0.95")),
        seed=int(seed) if seed else None,
        reasoning_effort=os.getenv("NEMOTRON_REASONING", "medium"),
        max_steps=int(os.getenv("MAX_STEPS", "30")),
        max_tokens=int(os.getenv("MAX_TOKENS", "8192")),
        max_context_tokens=int(os.getenv("MAX_CONTEXT_TOKENS", "6000")),
        timeout=float(os.getenv("LLM_TIMEOUT", "120")),
        max_wall_s=float(os.getenv("MAX_WALL_S", "0")),
        max_total_tokens=int(os.getenv("MAX_TOTAL_TOKENS", "0")),
        max_tool_calls=int(os.getenv("MAX_TOOL_CALLS", "0")),
    )
    if not 0 < cfg.temperature <= 1 or not 0 < cfg.top_p <= 1:
        raise ValueError("NEMOTRON_TEMPERATURE and NEMOTRON_TOP_P must be in (0, 1]")
    if cfg.reasoning_effort not in EFFORTS:
        raise ValueError(f"NEMOTRON_REASONING must be one of {', '.join(EFFORTS)}")
    return cfg
