"""Thin client for a locally hosted Llama model served by Ollama (no data leaves the machine)."""
from __future__ import annotations

import requests

import config

log = config.get_logger("llm")


class LLMUnavailable(RuntimeError):
    pass


def is_available() -> bool:
    try:
        tags = requests.get(f"{config.OLLAMA_URL}/api/tags", timeout=3).json()
        return any(m["name"].startswith(config.LLAMA_MODEL.split(":")[0]) for m in tags.get("models", []))
    except Exception:
        return False


def chat(messages: list[dict], temperature: float = 0.1, max_tokens: int = 700, json_mode: bool = False) -> str:
    payload = {"model": config.LLAMA_MODEL, "messages": messages, "stream": False,
               "options": {"temperature": temperature, "num_predict": max_tokens, "num_ctx": 8192}}
    if json_mode:
        payload["format"] = "json"
    try:
        r = requests.post(f"{config.OLLAMA_URL}/api/chat", json=payload, timeout=300)
        r.raise_for_status()
    except requests.RequestException as exc:
        raise LLMUnavailable(f"Ollama not reachable at {config.OLLAMA_URL} ({exc}). "
                             f"Start it and run: ollama pull {config.LLAMA_MODEL}") from exc
    return r.json()["message"]["content"].strip()


def embed(texts: list[str]) -> list[list[float]]:
    try:
        r = requests.post(f"{config.OLLAMA_URL}/api/embed", json={"model": config.EMBED_MODEL, "input": texts},
                          timeout=300)
        r.raise_for_status()
        return r.json()["embeddings"]
    except requests.RequestException as exc:
        raise LLMUnavailable(f"Embedding model {config.EMBED_MODEL} unavailable: {exc}") from exc
