"""Model providers for the Harness app: OpenAI, Anthropic, Google Gemini, any OpenAI-compatible URL and the
server's NVIDIA Nemotron key. Every client exposes the same chat() interface as agents.llm.LLM, so the
harness, baseline and simulator run unchanged whichever provider is selected."""
import json
import time

import config
from agents.llm import BudgetExceeded, _wire, fit_context

PROVIDERS = {
    "openai": {
        "name": "OpenAI", "kind": "openai", "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4.1", "models": ["gpt-4.1", "gpt-4.1-mini", "gpt-4o", "o4-mini"],
    },
    "anthropic": {
        "name": "Anthropic", "kind": "anthropic", "base_url": "https://api.anthropic.com",
        "default_model": "claude-sonnet-4-5", "models": ["claude-sonnet-4-5", "claude-opus-4-1", "claude-haiku-4-5"],
    },
    "gemini": {
        "name": "Google Gemini", "kind": "openai",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "default_model": "gemini-2.5-flash", "models": ["gemini-2.5-flash", "gemini-2.5-pro"],
    },
    "openai_compatible": {
        "name": "OpenAI-compatible URL", "kind": "openai", "base_url": "",
        "default_model": "", "models": [], "needs_url": True,
    },
    "nvidia": {
        "name": "NVIDIA Nemotron", "kind": "openai", "base_url": config.NVIDIA_BASE_URL,
        "default_model": config.MODEL, "models": [config.MODEL], "built_in": True,
    },
}
ADDABLE = ("openai", "anthropic", "gemini", "openai_compatible")


def _reasoning_model(model: str) -> bool:
    return model.lower().startswith(("o1", "o3", "o4"))


def _err(e: Exception) -> str:
    body = getattr(e, "body", None)
    if isinstance(body, dict):
        msg = body.get("error", body)
        if isinstance(msg, dict):
            msg = msg.get("message") or msg
        return f"{type(e).__name__}: {str(msg)[:280]}"
    return f"{type(e).__name__}: {str(e)[:280]}"


class ProviderClient:
    """One provider + key + model. Same chat() contract and limits as agents.llm.NemotronClient."""

    def __init__(self, provider: str, api_key: str, model: str, base_url: str = "",
                 cfg: config.Config | None = None):
        if provider not in PROVIDERS:
            raise ValueError(f"unknown provider {provider!r}")
        meta = PROVIDERS[provider]
        self.provider, self.kind, self.model = provider, meta["kind"], model or meta["default_model"]
        self.base_url = (base_url or meta["base_url"]).strip().rstrip("/")
        if not self.model:
            raise ValueError("a default model is required")
        if not self.base_url:
            raise ValueError("a base URL is required for an OpenAI-compatible provider")
        self.cfg = cfg or config.load()
        self.calls = self.input_tokens = self.output_tokens = 0
        self.started = time.monotonic()
        if self.kind == "anthropic":
            import httpx
            self.http = httpx.Client(timeout=self.cfg.timeout, headers={
                "x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        else:
            from openai import OpenAI
            self.client = OpenAI(api_key=api_key, base_url=self.base_url, max_retries=2, timeout=self.cfg.timeout)

    def _check_budget(self):
        c = self.cfg
        if self.calls >= c.max_steps:
            raise BudgetExceeded("max_steps")
        if c.max_wall_s and time.monotonic() - self.started > c.max_wall_s:
            raise BudgetExceeded("max_time")
        if c.max_total_tokens and self.input_tokens + self.output_tokens >= c.max_total_tokens:
            raise BudgetExceeded("max_tokens")

    def chat(self, messages: list, tools: list | None = None, schema: dict | None = None) -> dict:
        self._check_budget()
        self.calls += 1
        wire = [_wire(m) for m in fit_context(messages, self.cfg.max_context_tokens)]
        if self.kind == "anthropic":
            return self._chat_anthropic(wire, tools, schema)
        return self._chat_openai(wire, tools, schema)

    def _openai_kwargs(self, messages, tools, schema):
        c = self.cfg
        kw = {"model": self.model, "messages": messages}
        if _reasoning_model(self.model):
            kw["max_completion_tokens"] = c.max_tokens
        else:
            kw.update(max_tokens=c.max_tokens, temperature=c.temperature, top_p=c.top_p)
        if tools:
            kw["tools"] = tools
        if schema:
            if self.provider == "openai":
                kw["response_format"] = {"type": "json_schema",
                                         "json_schema": {"name": "reply", "schema": schema, "strict": True}}
            else:
                kw["response_format"] = {"type": "json_object"}
        return kw

    def _chat_openai(self, messages, tools, schema) -> dict:
        kw = self._openai_kwargs(messages, tools, schema)
        try:
            resp = self.client.chat.completions.create(**kw)
        except Exception as e:
            # Some OpenAI-compatible servers reject json_schema / json_object. The prompts already ask for JSON.
            if schema and getattr(e, "status_code", None) == 400:
                kw.pop("response_format", None)
                resp = self.client.chat.completions.create(**kw)
            else:
                raise
        u = resp.usage
        self.input_tokens += (u and u.prompt_tokens) or 0
        self.output_tokens += (u and u.completion_tokens) or 0
        m = resp.choices[0].message
        return {"role": "assistant", "content": m.content or "", "reasoning": "",
                "tool_calls": [{"id": tc.id, "type": "function",
                                "function": {"name": tc.function.name, "arguments": tc.function.arguments or "{}"}}
                               for tc in (m.tool_calls or [])]}

    def _anthropic_body(self, wire, tools, schema):
        system = "\n\n".join(str(m.get("content") or "") for m in wire if m["role"] == "system")
        if schema:
            system += "\n\nReply with only JSON that follows this schema: " + json.dumps(schema)
        msgs = []
        for m in wire:
            role = m["role"]
            if role == "system":
                continue
            if role == "tool":
                block = {"type": "tool_result", "tool_use_id": m.get("tool_call_id") or "",
                         "content": str(m.get("content") or "")}
                if msgs and msgs[-1]["role"] == "user" and isinstance(msgs[-1]["content"], list):
                    msgs[-1]["content"].append(block)
                else:
                    msgs.append({"role": "user", "content": [block]})
            elif role == "assistant":
                content = []
                if m.get("content"):
                    content.append({"type": "text", "text": str(m["content"])})
                for tc in m.get("tool_calls") or []:
                    try:
                        inp = json.loads(tc["function"].get("arguments") or "{}")
                    except (json.JSONDecodeError, TypeError):
                        inp = {}
                    content.append({"type": "tool_use", "id": tc.get("id") or f"toolu_{len(content)}",
                                    "name": tc["function"]["name"], "input": inp if isinstance(inp, dict) else {}})
                msgs.append({"role": "assistant", "content": content or [{"type": "text", "text": "..."}]})
            else:
                text = str(m.get("content") or "")
                if msgs and msgs[-1]["role"] == "user" and isinstance(msgs[-1]["content"], str):
                    msgs[-1]["content"] += "\n\n" + text
                else:
                    msgs.append({"role": "user", "content": text})
        body = {"model": self.model, "max_tokens": self.cfg.max_tokens, "messages": msgs}
        if system:
            body["system"] = system
        if tools:
            body["tools"] = [{"name": t["function"]["name"], "description": t["function"].get("description", ""),
                              "input_schema": t["function"]["parameters"]} for t in tools]
        return body

    def _chat_anthropic(self, wire, tools, schema) -> dict:
        r = self.http.post(f"{self.base_url}/v1/messages", json=self._anthropic_body(wire, tools, schema))
        if r.status_code >= 400:
            raise RuntimeError(f"Anthropic API error {r.status_code}: {r.text[:280]}")
        data = r.json()
        u = data.get("usage") or {}
        self.input_tokens += u.get("input_tokens") or 0
        self.output_tokens += u.get("output_tokens") or 0
        texts, tcs = [], []
        for b in data.get("content") or []:
            if b.get("type") == "text":
                texts.append(b.get("text") or "")
            elif b.get("type") == "tool_use":
                tcs.append({"id": b.get("id") or f"toolu_{len(tcs)}", "type": "function",
                            "function": {"name": b.get("name") or "",
                                         "arguments": json.dumps(b.get("input") or {})}})
        return {"role": "assistant", "content": "\n".join(texts), "reasoning": "", "tool_calls": tcs}


def test_connection(provider: str, api_key: str, model: str = "", base_url: str = "") -> dict:
    """One tiny request to prove the key, endpoint and model work. Never saves anything."""
    meta = PROVIDERS.get(provider)
    if not meta:
        raise ValueError("unknown provider")
    model = (model or meta["default_model"]).strip()
    if not model:
        raise ValueError("a default model is required")
    if not api_key:
        raise ValueError("an API key is required")
    url = (base_url or meta["base_url"]).strip().rstrip("/")
    if not url:
        raise ValueError("a base URL is required for an OpenAI-compatible provider")
    t0 = time.monotonic()
    try:
        if meta["kind"] == "anthropic":
            import httpx
            r = httpx.post(f"{url}/v1/messages", timeout=20, headers={
                "x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                json={"model": model, "max_tokens": 8, "messages": [{"role": "user", "content": "Reply with OK."}]})
            if r.status_code >= 400:
                return {"ok": False, "seconds": round(time.monotonic() - t0, 2), "model": model,
                        "error": f"HTTP {r.status_code}: {r.text[:240]}"}
            blocks = r.json().get("content") or []
            reply = " ".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        else:
            from openai import OpenAI
            client = OpenAI(api_key=api_key, base_url=url, max_retries=0, timeout=20)
            kw = {"model": model, "messages": [{"role": "user", "content": "Reply with OK."}]}
            if _reasoning_model(model):
                kw["max_completion_tokens"] = 8
            else:
                kw["max_tokens"] = 8
            resp = client.chat.completions.create(**kw)
            reply = resp.choices[0].message.content or ""
        return {"ok": True, "seconds": round(time.monotonic() - t0, 2), "model": model,
                "reply": reply.strip()[:80]}
    except Exception as e:  # network, auth, quota: report instead of crashing the page
        return {"ok": False, "seconds": round(time.monotonic() - t0, 2), "model": model, "error": _err(e)}
