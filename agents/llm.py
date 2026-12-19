"""Shared model client. Baseline and harness MUST both use this: same model, temperature,
seed, per-call max_tokens, context cap and step budget."""
import json
import time

from opentelemetry import trace

import config

tracer = trace.get_tracer(__name__)


class BudgetExceeded(Exception):
    """str(e) names the limit that was hit: max_steps, max_time, max_tokens, max_tool_calls or cancelled."""


def _est(m) -> int:
    return len(json.dumps(m, default=str)) // 4  # ponytail: ~4 chars/token estimate, swap for a tokenizer if precision matters


def fit_context(messages: list, limit: int) -> list:
    """Keep all leading system messages, then as many of the newest turns as fit in `limit`.
    An assistant tool-call message and its tool results are kept or dropped together."""
    n = next((i for i, m in enumerate(messages) if m["role"] != "system"), len(messages))
    system, units = messages[:n], []
    for m in messages[n:]:
        if m["role"] == "tool" and units:
            units[-1].append(m)
        else:
            units.append([m])
    budget = limit - sum(map(_est, system))
    kept = []
    for u in reversed(units):
        cost = sum(map(_est, u))
        if kept and cost > budget:
            break
        kept.insert(0, u)
        budget -= cost
    if len(kept) < len(units):
        kept.insert(0, [{"role": "user", "content": "(earlier conversation truncated to fit the context window)"}])
    return system + [m for u in kept for m in u]


class LLM:
    def __init__(self, cfg: config.Config | None = None):
        from openai import OpenAI
        self.cfg = cfg or config.load()
        if not self.cfg.api_key:
            raise RuntimeError("LLM_API_KEY is not set (copy .env.example to .env)")
        self.client = OpenAI(api_key=self.cfg.api_key, base_url=self.cfg.base_url, max_retries=8,
                             timeout=self.cfg.timeout)
        self.calls = self.input_tokens = self.output_tokens = 0
        self.started = time.monotonic()

    def chat(self, messages: list, tools: list | None = None) -> dict:
        c = self.cfg
        if self.calls >= c.max_steps:
            raise BudgetExceeded("max_steps")
        if c.max_wall_s and time.monotonic() - self.started > c.max_wall_s:
            raise BudgetExceeded("max_time")
        if c.max_total_tokens and self.input_tokens + self.output_tokens >= c.max_total_tokens:
            raise BudgetExceeded("max_tokens")
        self.calls += 1
        kw = dict(model=self.cfg.model, temperature=self.cfg.temperature, max_tokens=self.cfg.max_tokens,
                  messages=fit_context(messages, self.cfg.max_context_tokens))
        if self.cfg.seed is not None:
            kw["seed"] = self.cfg.seed
        if tools:
            kw["tools"] = tools
        with tracer.start_as_current_span("llm.chat") as span:
            resp = self.client.chat.completions.create(**kw)
            u = resp.usage
            self.input_tokens += (u and u.prompt_tokens) or 0
            self.output_tokens += (u and u.completion_tokens) or 0
            m = resp.choices[0].message
            # gen_ai.* are the OpenTelemetry GenAI names; Langfuse reads them as a generation with token usage
            span.set_attributes({"langfuse.observation.type": "generation", "gen_ai.request.model": self.cfg.model,
                                 "gen_ai.usage.input_tokens": (u and u.prompt_tokens) or 0,
                                 "gen_ai.usage.output_tokens": (u and u.completion_tokens) or 0,
                                 "llm.step": self.calls, "llm.tool_calls": len(m.tool_calls or [])})
        return {"role": "assistant", "content": m.content or "",
                "tool_calls": [{"id": tc.id, "type": "function",
                                "function": {"name": tc.function.name, "arguments": tc.function.arguments or "{}"},
                                # Gemini 3 needs its thought_signature sent back on the next turn, or it returns 400
                                **({"extra_content": x} if (x := (tc.model_extra or {}).get("extra_content")) else {})}
                               for tc in (m.tool_calls or [])]}
