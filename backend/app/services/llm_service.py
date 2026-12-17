"""Large-language-model clients (Gemini and OpenAI) behind one tiny interface.

The two providers are called through their public REST APIs with ``httpx`` instead of SDKs: the
request is a few lines of JSON, there is no heavy dependency, and tests can intercept every byte
with ``httpx.MockTransport``.

Safety rules enforced here:

* The API key lives only in the environment (``LLM_API_KEY``). It is sent in a request header, never
  in a URL or a body, so it cannot end up in an access log, an exception message or a traceback.
* Errors are reduced to a small set of safe messages. Provider response bodies are NOT copied into
  exceptions or logs (they can echo the prompt, i.e. the user's document text).
* If no key is configured, ``get_llm_client`` raises ``LLMNotConfigured``. The product never invents
  an answer to cover for a missing model.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

_GEMINI_BASE = "https://generativelanguage.googleapis.com"
_OPENAI_BASE = "https://api.openai.com"


class LLMError(Exception):
    """The model call failed. ``str(exc)`` is safe to show to a user."""


class LLMNotConfigured(LLMError):
    """No API key is configured for the selected provider."""


@dataclass(frozen=True)
class LLMResult:
    text: str
    provider: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    finish_reason: str | None = None


class LLMClient(Protocol):
    provider: str
    model: str

    def generate(self, system: str, user: str) -> LLMResult:
        """One non-streaming completion for a system prompt and a user message."""
        ...

    def stream(self, system: str, user: str) -> Iterator[str | LLMResult]:
        """Yield text deltas as they arrive, then ONE final ``LLMResult`` (full text, tokens, finish reason)."""
        ...


def _raise_for_status(response: httpx.Response) -> None:
    code = response.status_code
    if code < 400:
        return
    if code in (401, 403):
        raise LLMError("The language model rejected the credentials. Check LLM_API_KEY.")
    if code == 404:
        raise LLMError("The language model was not found. Check LLM_MODEL.")
    if code == 429:
        raise LLMError("The language model is rate limited or out of quota. Try again later.")
    if 500 <= code < 600:
        raise LLMError("The language model service is temporarily unavailable.")
    raise LLMError("The language model request was rejected.")


class _HTTPClientBase:
    provider = ""

    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        temperature: float,
        max_output_tokens: int,
        timeout: float,
        base_url: str | None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self.model = model
        self._temperature = temperature
        self._max_tokens = max_output_tokens
        self._base_url = (base_url or self._default_base).rstrip("/")
        self._http = httpx.Client(timeout=timeout, transport=transport)

    _default_base = ""

    def _post(self, url: str, headers: dict[str, str], body: dict) -> dict:
        try:
            response = self._http.post(url, headers=headers, json=body)
        except httpx.TimeoutException:
            raise LLMError("The language model took too long to respond.") from None
        except httpx.HTTPError:
            raise LLMError("The language model could not be reached.") from None
        _raise_for_status(response)
        try:
            return response.json()
        except ValueError:
            raise LLMError("The language model returned an unreadable response.") from None


    def _stream_data(self, url: str, headers: dict[str, str], body: dict) -> Iterator[dict]:
        """POST and yield the JSON payload of every server-sent ``data:`` line (``[DONE]`` ends it)."""
        try:
            with self._http.stream("POST", url, headers=headers, json=body) as response:
                _raise_for_status(response)  # reads no body: provider error text is never copied
                for line in response.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if not payload or payload == "[DONE]":
                        continue
                    try:
                        yield json.loads(payload)
                    except ValueError:
                        raise LLMError("The language model returned an unreadable response.") from None
        except httpx.TimeoutException:
            raise LLMError("The language model took too long to respond.") from None
        except httpx.HTTPError:
            raise LLMError("The language model could not be reached.") from None


class GeminiClient(_HTTPClientBase):
    """Google Gemini ``generateContent`` API."""

    provider = "gemini"
    _default_base = _GEMINI_BASE

    def generate(self, system: str, user: str) -> LLMResult:
        url = f"{self._base_url}/v1beta/models/{self.model}:generateContent"
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": self._temperature, "maxOutputTokens": self._max_tokens},
        }
        data = self._post(url, {"x-goog-api-key": self._api_key, "Content-Type": "application/json"}, body)
        candidates = data.get("candidates") or []
        if not candidates:  # e.g. the prompt itself was blocked by the provider's safety filter
            raise LLMError("The language model returned no answer.")
        candidate = candidates[0]
        parts = (candidate.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts).strip()
        usage = data.get("usageMetadata") or {}
        return LLMResult(
            text=text,
            provider=self.provider,
            model=self.model,
            input_tokens=usage.get("promptTokenCount"),
            output_tokens=usage.get("candidatesTokenCount"),
            finish_reason=candidate.get("finishReason"),
        )


    def stream(self, system: str, user: str) -> Iterator[str | LLMResult]:
        url = f"{self._base_url}/v1beta/models/{self.model}:streamGenerateContent?alt=sse"
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": self._temperature, "maxOutputTokens": self._max_tokens},
        }
        headers = {"x-goog-api-key": self._api_key, "Content-Type": "application/json"}
        pieces: list[str] = []
        usage: dict = {}
        finish: str | None = None
        for data in self._stream_data(url, headers, body):
            usage = data.get("usageMetadata") or usage
            for candidate in data.get("candidates") or []:
                finish = candidate.get("finishReason") or finish
                for part in (candidate.get("content") or {}).get("parts") or []:
                    if part.get("text"):
                        pieces.append(part["text"])
                        yield part["text"]
        if not pieces:
            raise LLMError("The language model returned no answer.")
        yield LLMResult(
            text="".join(pieces).strip(), provider=self.provider, model=self.model,
            input_tokens=usage.get("promptTokenCount"), output_tokens=usage.get("candidatesTokenCount"),
            finish_reason=finish,
        )


class OpenAIClient(_HTTPClientBase):
    """OpenAI Chat Completions API (also works with OpenAI-compatible gateways via LLM_BASE_URL)."""

    provider = "openai"
    _default_base = _OPENAI_BASE

    def generate(self, system: str, user: str) -> LLMResult:
        url = f"{self._base_url}/v1/chat/completions"
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": self._temperature,
            "max_completion_tokens": self._max_tokens,
        }
        data = self._post(url, {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}, body)
        choices = data.get("choices") or []
        if not choices:
            raise LLMError("The language model returned no answer.")
        choice = choices[0]
        text = ((choice.get("message") or {}).get("content") or "").strip()
        usage = data.get("usage") or {}
        return LLMResult(
            text=text,
            provider=self.provider,
            model=self.model,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            finish_reason=choice.get("finish_reason"),
        )


    def stream(self, system: str, user: str) -> Iterator[str | LLMResult]:
        url = f"{self._base_url}/v1/chat/completions"
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": self._temperature,
            "max_completion_tokens": self._max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        pieces: list[str] = []
        usage: dict = {}
        finish: str | None = None
        for data in self._stream_data(url, headers, body):
            usage = data.get("usage") or usage
            for choice in data.get("choices") or []:
                finish = choice.get("finish_reason") or finish
                delta = (choice.get("delta") or {}).get("content")
                if delta:
                    pieces.append(delta)
                    yield delta
        if not pieces:
            raise LLMError("The language model returned no answer.")
        yield LLMResult(
            text="".join(pieces).strip(), provider=self.provider, model=self.model,
            input_tokens=usage.get("prompt_tokens"), output_tokens=usage.get("completion_tokens"),
            finish_reason=finish,
        )


def build_llm_client(settings: Settings, transport: httpx.BaseTransport | None = None) -> LLMClient:
    """Create a client for the configured provider, or raise ``LLMNotConfigured``."""
    if settings.llm_api_key is None:
        raise LLMNotConfigured("The language model is not configured. Set LLM_API_KEY (and LLM_PROVIDER, LLM_MODEL).")
    cls = GeminiClient if settings.llm_provider == "gemini" else OpenAIClient
    return cls(
        settings.llm_api_key.get_secret_value(),
        settings.llm_model,
        temperature=settings.llm_temperature,
        max_output_tokens=settings.llm_max_output_tokens,
        timeout=settings.llm_timeout_seconds,
        base_url=settings.llm_base_url,
        transport=transport,
    )


_client: LLMClient | None = None
_client_key: tuple | None = None


def get_llm_client(settings: Settings | None = None) -> LLMClient:
    """Shared client (keeps the HTTP connection pool). Rebuilt if the configuration changes."""
    global _client, _client_key
    s = settings or get_settings()
    key = (s.llm_provider, s.llm_model, s.llm_base_url, s.llm_api_key.get_secret_value() if s.llm_api_key else None)
    if _client is None or _client_key != key:
        _client = build_llm_client(s)
        _client_key = key
    return _client
