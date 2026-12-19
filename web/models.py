"""Saved LLM connections. Every provider is reached through its OpenAI-compatible endpoint, so baseline and
harness share one client (agents/llm.py) whatever the provider. API keys are Fernet-encrypted at rest
(data/arena.db) and never leave the server: the API returns only the last 4 characters."""
import dataclasses
import os
import sqlite3
import time
import uuid
from pathlib import Path

from cryptography.fernet import Fernet

import config

DATA = Path(__file__).resolve().parents[1] / "data"
PROVIDERS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1/",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
    "deepseek": "https://api.deepseek.com",
    "groq": "https://api.groq.com/openai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "custom": "",
}
PUBLIC = ("id", "name", "provider", "model", "base_url", "temperature", "max_tokens", "timeout",
          "price_in", "price_out", "status", "checked_at", "key_hint")
LIMITS = ("max_steps", "max_wall_s", "max_total_tokens", "max_tool_calls", "max_context_tokens")


def _fernet() -> Fernet:
    key = os.getenv("ARENA_SECRET_KEY")
    if not key:  # ponytail: key file next to the db; set ARENA_SECRET_KEY (e.g. from a secret manager) in production
        p = DATA / "secret.key"
        if not p.exists():
            DATA.mkdir(exist_ok=True)
            p.write_bytes(Fernet.generate_key())
        key = p.read_bytes()
    return Fernet(key)


def probe(base_url: str, api_key: str, model: str, timeout: float) -> str:
    """One tiny chat request, the same call the agents make. Returns 'ok' or the provider's error."""
    from openai import OpenAI
    try:
        OpenAI(api_key=api_key, base_url=base_url, timeout=timeout, max_retries=0).chat.completions.create(
            model=model, messages=[{"role": "user", "content": "Reply with OK."}], max_tokens=16)
        return "ok"
    except Exception as e:
        return f"{type(e).__name__}: {e}"[:300]


class Store:
    def __init__(self, path: Path | str = DATA / "arena.db"):
        Path(path).parent.mkdir(exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("""CREATE TABLE IF NOT EXISTS models(id TEXT PRIMARY KEY, name TEXT NOT NULL,
            provider TEXT NOT NULL, model TEXT NOT NULL, base_url TEXT NOT NULL, key_enc BLOB NOT NULL,
            key_hint TEXT, temperature REAL NOT NULL, max_tokens INTEGER NOT NULL, timeout REAL NOT NULL,
            price_in REAL, price_out REAL, status TEXT, checked_at REAL)""")
        self.fernet = _fernet()

    def _env(self) -> dict | None:
        """The model from .env, shown read-only so the CLI setup keeps working."""
        c = config.load()
        if not c.api_key:
            return None
        return {"id": "env", "name": f"{c.model} (.env)", "provider": "env", "model": c.model,
                "base_url": c.base_url, "temperature": c.temperature, "max_tokens": c.max_tokens,
                "timeout": c.timeout, "price_in": None, "price_out": None, "status": "unchecked",
                "checked_at": None, "key_hint": c.api_key[-4:]}

    def list(self) -> list:
        rows = [{k: r[k] for k in PUBLIC} for r in self.conn.execute("SELECT * FROM models ORDER BY name")]
        return ([e] if (e := self._env()) else []) + rows

    def get(self, mid: str) -> dict:
        m = next((m for m in self.list() if m["id"] == mid), None)
        if not m:
            raise KeyError(f"unknown model {mid!r}")
        return m

    def add(self, b: dict) -> dict:
        provider = str(b.get("provider", ""))
        if provider not in PROVIDERS:
            raise ValueError(f"provider must be one of {', '.join(PROVIDERS)}")
        base_url = str(b.get("base_url") or PROVIDERS[provider]).strip()
        key, model = str(b.get("api_key", "")).strip(), str(b.get("model", "")).strip()
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("base URL must start with http:// or https://")
        if not key or not model:
            raise ValueError("API key and model name are required")
        temperature, max_tokens = float(b.get("temperature") or 0), int(b.get("max_tokens") or 1024)
        timeout = float(b.get("timeout") or 60)
        if not (0 <= temperature <= 2 and 16 <= max_tokens <= 32768 and 1 <= timeout <= 600):
            raise ValueError("temperature 0-2, max tokens 16-32768, timeout 1-600 s")
        status = probe(base_url, key, model, timeout)
        if status != "ok":  # validate before saving: a key that cannot make the agents' call is never stored
            raise ValueError(f"connection test failed: {status}")
        price = lambda k: float(b[k]) if b.get(k) not in (None, "") else None  # noqa: E731
        mid = uuid.uuid4().hex[:8]
        with self.conn:
            self.conn.execute("INSERT INTO models VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                mid, str(b.get("name") or model)[:80], provider, model, base_url,
                self.fernet.encrypt(key.encode()), key[-4:], temperature, max_tokens, timeout,
                price("price_in"), price("price_out"), "ok", time.time()))
        return self.get(mid)

    def delete(self, mid: str) -> dict:
        with self.conn:
            self.conn.execute("DELETE FROM models WHERE id = ?", (mid,))
        return {"deleted": mid}

    def config(self, mid: str, limits: dict | None = None) -> config.Config:
        """A Config for model `mid`. Run limits come from `limits`, else from .env; a run applies the same
        limits to every mode and model."""
        base = config.load()
        if mid != "env":
            r = self.conn.execute("SELECT * FROM models WHERE id = ?", (mid,)).fetchone()
            if not r:
                raise KeyError(f"unknown model {mid!r}")
            base = dataclasses.replace(base, api_key=self.fernet.decrypt(r["key_enc"]).decode(),
                                       base_url=r["base_url"], model=r["model"], temperature=r["temperature"],
                                       max_tokens=r["max_tokens"], timeout=r["timeout"], seed=None)
        elif not base.api_key:
            raise KeyError("no model in .env")
        lim = {k: v for k, v in (limits or {}).items() if k in LIMITS and v not in (None, "")}
        return dataclasses.replace(base, **{k: type(getattr(base, k))(v) for k, v in lim.items()})

    def test(self, mid: str) -> dict:
        c = self.config(mid)
        status = probe(c.base_url, c.api_key, c.model, c.timeout)
        if mid != "env":
            with self.conn:
                self.conn.execute("UPDATE models SET status = ?, checked_at = ? WHERE id = ?",
                                  (status if status == "ok" else "error", time.time(), mid))
        return {"id": mid, "status": status}
