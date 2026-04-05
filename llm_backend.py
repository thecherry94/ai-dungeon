"""LLM backend abstraction — Ollama and OpenRouter implementations."""

from __future__ import annotations

import json
import logging
from typing import Any, Protocol

import httpx
import ollama

logger = logging.getLogger(__name__)


class LLMBackend(Protocol):
    """Protocol for LLM backends. Narrator talks to this, never to a specific provider."""

    def chat(self, model: str, messages: list[dict], temperature: float, max_tokens: int) -> str: ...
    def chat_json(self, model: str, messages: list[dict], schema: dict, temperature: float, max_tokens: int) -> dict: ...
    def list_models(self) -> list[str]: ...
    def is_available(self) -> bool: ...


# ---------------------------------------------------------------------------
# Ollama
# ---------------------------------------------------------------------------

class OllamaBackend:
    """Local LLM via Ollama."""

    def __init__(self) -> None:
        self._available: bool | None = None

    def is_available(self) -> bool:
        if self._available is None:
            try:
                ollama.list()
                self._available = True
            except Exception:
                self._available = False
        return self._available

    def list_models(self) -> list[str]:
        try:
            response = ollama.list()
            return [m.model for m in response.models]
        except Exception:
            return []

    def chat(self, model: str, messages: list[dict], temperature: float = 0.9, max_tokens: int = 256) -> str:
        response = ollama.chat(
            model=model,
            messages=messages,
            options={"temperature": temperature, "num_predict": max_tokens},
        )
        return response.message.content.strip()

    def chat_json(self, model: str, messages: list[dict], schema: dict, temperature: float = 0.8, max_tokens: int = 4096) -> dict:
        response = ollama.chat(
            model=model,
            messages=messages,
            format=schema,
            options={"temperature": temperature, "num_predict": max_tokens},
        )
        return json.loads(response.message.content)


# ---------------------------------------------------------------------------
# OpenRouter
# ---------------------------------------------------------------------------

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

# Good models for creative writing / RP on OpenRouter
OPENROUTER_MODELS = [
    "qwen/qwen3-14b",
    "qwen/qwen3-8b",
    "google/gemma-3-12b-it",
    "mistralai/mistral-nemo",
    "meta-llama/llama-4-scout",
    "meta-llama/llama-4-maverick",
    "deepseek/deepseek-chat-v3-0324",
    "anthropic/claude-sonnet-4",
]


class OpenRouterBackend:
    """Cloud LLM via OpenRouter's OpenAI-compatible API."""

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self._client = httpx.Client(timeout=120.0)
        self._available: bool | None = None

    def is_available(self) -> bool:
        if self._available is None:
            if not self.api_key:
                self._available = False
                return False
            try:
                # Quick auth check
                resp = self._client.get(
                    "https://openrouter.ai/api/v1/models",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
                self._available = resp.status_code == 200
            except Exception:
                self._available = False
        return self._available

    def list_models(self) -> list[str]:
        """Fetch live model list from OpenRouter, fallback to curated list."""
        try:
            resp = self._client.get(
                "https://openrouter.ai/api/v1/models",
                headers={"Authorization": f"Bearer {self.api_key}"} if self.api_key else {},
            )
            if resp.status_code == 200:
                data = resp.json()
                return [m["id"] for m in data.get("data", []) if m.get("id")]
        except Exception:
            pass
        return list(OPENROUTER_MODELS)

    def chat(self, model: str, messages: list[dict], temperature: float = 0.9, max_tokens: int = 256) -> str:
        data = self._request(model, messages, temperature, max_tokens)
        return data["choices"][0]["message"]["content"].strip()

    def chat_json(self, model: str, messages: list[dict], schema: dict, temperature: float = 0.8, max_tokens: int = 4096) -> dict:
        # Inject JSON instruction into system message
        json_instruction = "\n\nYou MUST respond with valid JSON only. No markdown, no explanation, just JSON."
        patched = list(messages)
        if patched and patched[0]["role"] == "system":
            patched[0] = {**patched[0], "content": patched[0]["content"] + json_instruction}

        data = self._request(
            model, patched, temperature, max_tokens,
            response_format={"type": "json_object"},
        )
        text = data["choices"][0]["message"]["content"].strip()
        # Strip markdown code fences if present
        if text.startswith("```"):
            lines = text.split("\n")
            text = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
        return json.loads(text)

    def _request(
        self,
        model: str,
        messages: list[dict],
        temperature: float,
        max_tokens: int,
        response_format: dict | None = None,
    ) -> dict:
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if response_format:
            body["response_format"] = response_format

        resp = self._client.post(
            OPENROUTER_URL,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "X-OpenRouter-Title": "Catacombs",
            },
            json=body,
        )
        resp.raise_for_status()
        return resp.json()


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

def create_backend(backend_type: str, api_key: str = "") -> OllamaBackend | OpenRouterBackend:
    if backend_type == "openrouter":
        return OpenRouterBackend(api_key)
    return OllamaBackend()
