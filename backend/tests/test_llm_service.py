"""Provider clients, tested against mocked HTTP: request shape, secrecy of the key, safe error messages."""

from __future__ import annotations

import json

import httpx
import pytest

from app.core.config import Settings
from app.services.llm_service import (
    GeminiClient,
    LLMError,
    LLMNotConfigured,
    OpenAIClient,
    build_llm_client,
)

KEY = "sk-test-VERY-SECRET-key-123456"
BODY_ECHO = "PROVIDER-BODY-SHOULD-NEVER-BE-COPIED"


def make_settings(**overrides) -> Settings:
    values = dict(
        _env_file=None, app_env="test", app_secret_key="test-secret-key-for-unit-tests-0123456789",
        llm_provider="gemini", llm_model="test-model", llm_api_key=KEY,
    )
    values.update(overrides)
    return Settings(**values)


def capture(response: httpx.Response):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return response

    return httpx.MockTransport(handler), seen


GEMINI_OK = {
    "candidates": [{"content": {"parts": [{"text": "Hello "}, {"text": "world [1]"}]}, "finishReason": "STOP"}],
    "usageMetadata": {"promptTokenCount": 11, "candidatesTokenCount": 5},
}
OPENAI_OK = {
    "choices": [{"message": {"content": "Hi there [1]"}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 12, "completion_tokens": 4},
}


class TestGemini:
    def test_request_shape_and_parsing(self):
        transport, seen = capture(httpx.Response(200, json=GEMINI_OK))
        client = build_llm_client(make_settings(), transport)
        result = client.generate("SYSTEM RULES", "USER MESSAGE")

        request = seen[0]
        assert request.method == "POST"
        assert request.url.path == "/v1beta/models/test-model:generateContent"
        body = json.loads(request.content)
        assert body["systemInstruction"]["parts"][0]["text"] == "SYSTEM RULES"
        assert body["contents"][0]["role"] == "user"
        assert body["contents"][0]["parts"][0]["text"] == "USER MESSAGE"
        assert body["generationConfig"]["temperature"] == pytest.approx(0.1)
        assert body["generationConfig"]["maxOutputTokens"] == 700

        assert result.text == "Hello world [1]"
        assert (result.provider, result.model) == ("gemini", "test-model")
        assert (result.input_tokens, result.output_tokens, result.finish_reason) == (11, 5, "STOP")

    def test_key_is_sent_in_a_header_only(self):
        transport, seen = capture(httpx.Response(200, json=GEMINI_OK))
        build_llm_client(make_settings(), transport).generate("s", "u")
        request = seen[0]
        assert request.headers["x-goog-api-key"] == KEY
        assert KEY not in str(request.url)
        assert KEY.encode() not in request.content

    def test_no_candidates_is_an_error(self):
        transport, _ = capture(httpx.Response(200, json={"candidates": [], "promptFeedback": {"blockReason": "SAFETY"}}))
        with pytest.raises(LLMError) as exc:
            build_llm_client(make_settings(), transport).generate("s", "u")
        assert "SAFETY" not in str(exc.value)


class TestOpenAI:
    def settings(self, **kw):
        return make_settings(llm_provider="openai", llm_model="gpt-test", **kw)

    def test_request_shape_and_parsing(self):
        transport, seen = capture(httpx.Response(200, json=OPENAI_OK))
        client = build_llm_client(self.settings(), transport)
        assert isinstance(client, OpenAIClient)
        result = client.generate("SYSTEM RULES", "USER MESSAGE")

        request = seen[0]
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        assert body["model"] == "gpt-test"
        assert body["messages"] == [
            {"role": "system", "content": "SYSTEM RULES"},
            {"role": "user", "content": "USER MESSAGE"},
        ]
        assert body["max_completion_tokens"] == 700
        assert result.text == "Hi there [1]"
        assert (result.input_tokens, result.output_tokens, result.finish_reason) == (12, 4, "stop")

    def test_key_is_a_bearer_header_only(self):
        transport, seen = capture(httpx.Response(200, json=OPENAI_OK))
        build_llm_client(self.settings(), transport).generate("s", "u")
        request = seen[0]
        assert request.headers["authorization"] == f"Bearer {KEY}"
        assert KEY not in str(request.url)
        assert KEY.encode() not in request.content

    def test_base_url_override_is_used(self):
        transport, seen = capture(httpx.Response(200, json=OPENAI_OK))
        build_llm_client(self.settings(llm_base_url="http://127.0.0.1:9999"), transport).generate("s", "u")
        assert seen[0].url.host == "127.0.0.1" and seen[0].url.port == 9999

    def test_empty_choices_is_an_error(self):
        transport, _ = capture(httpx.Response(200, json={"choices": []}))
        with pytest.raises(LLMError):
            build_llm_client(self.settings(), transport).generate("s", "u")


@pytest.mark.parametrize("provider", ["gemini", "openai"])
class TestErrors:
    def client(self, provider, response=None, handler=None):
        transport = httpx.MockTransport(handler) if handler else capture(response)[0]
        return build_llm_client(make_settings(llm_provider=provider), transport)

    @pytest.mark.parametrize(
        "status_code, fragment",
        [(401, "credentials"), (403, "credentials"), (404, "model"), (429, "rate"), (500, "unavailable"), (503, "unavailable"), (400, "rejected")],
    )
    def test_status_codes_map_to_safe_messages(self, provider, status_code, fragment):
        client = self.client(provider, httpx.Response(status_code, text=f"{BODY_ECHO} {KEY}"))
        with pytest.raises(LLMError) as exc:
            client.generate("s", "u")
        message = str(exc.value)
        assert fragment in message.lower()
        assert BODY_ECHO not in message and KEY not in message  # provider bodies are never copied

    def test_timeout(self, provider):
        def handler(request):
            raise httpx.ReadTimeout("slow", request=request)

        with pytest.raises(LLMError) as exc:
            self.client(provider, handler=handler).generate("s", "u")
        assert "too long" in str(exc.value)

    def test_connection_error_does_not_leak_details(self, provider):
        def handler(request):
            raise httpx.ConnectError(f"cannot connect {KEY}", request=request)

        with pytest.raises(LLMError) as exc:
            self.client(provider, handler=handler).generate("s", "u")
        assert KEY not in str(exc.value)

    def test_invalid_json_body(self, provider):
        with pytest.raises(LLMError) as exc:
            self.client(provider, httpx.Response(200, text="<html>not json</html>")).generate("s", "u")
        assert "<html>" not in str(exc.value)


class TestFactory:
    def test_missing_key_raises_not_configured(self):
        with pytest.raises(LLMNotConfigured):
            build_llm_client(make_settings(llm_api_key=None))

    def test_provider_selects_client(self):
        assert isinstance(build_llm_client(make_settings(llm_provider="gemini")), GeminiClient)
        assert isinstance(build_llm_client(make_settings(llm_provider="openai")), OpenAIClient)

    def test_key_is_not_in_settings_repr(self):
        assert KEY not in repr(make_settings())


def sse(*payloads, done=False) -> bytes:
    lines = [f"data: {json.dumps(p)}\n\n" for p in payloads]
    if done:
        lines.append("data: [DONE]\n\n")
    return "".join(lines).encode()


def collect(stream):
    items = list(stream)
    return [i for i in items if isinstance(i, str)], items[-1]


class TestStreaming:
    def test_gemini_stream(self):
        body = sse(
            {"candidates": [{"content": {"parts": [{"text": "Hello "}]}}]},
            {"candidates": [{"content": {"parts": [{"text": "world [1]"}]}, "finishReason": "STOP"}],
             "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 3}},
        )
        transport, seen = capture(httpx.Response(200, content=body, headers={"content-type": "text/event-stream"}))
        deltas, final = collect(build_llm_client(make_settings(), transport).stream("SYS", "USR"))
        assert deltas == ["Hello ", "world [1]"]
        assert (final.text, final.input_tokens, final.output_tokens, final.finish_reason) == ("Hello world [1]", 9, 3, "STOP")
        request = seen[0]
        assert request.url.path == "/v1beta/models/test-model:streamGenerateContent"
        assert request.url.params["alt"] == "sse"
        assert request.headers["x-goog-api-key"] == KEY and KEY not in str(request.url)

    def test_openai_stream(self):
        body = sse(
            {"choices": [{"delta": {"role": "assistant"}}]},
            {"choices": [{"delta": {"content": "Hi "}}]},
            {"choices": [{"delta": {"content": "there [1]"}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 2}},
            done=True,
        )
        transport, seen = capture(httpx.Response(200, content=body))
        client = build_llm_client(make_settings(llm_provider="openai", llm_model="gpt-test"), transport)
        deltas, final = collect(client.stream("SYS", "USR"))
        assert deltas == ["Hi ", "there [1]"]
        assert (final.text, final.input_tokens, final.output_tokens, final.finish_reason) == ("Hi there [1]", 7, 2, "stop")
        sent = json.loads(seen[0].content)
        assert sent["stream"] is True and sent["stream_options"] == {"include_usage": True}
        assert seen[0].headers["authorization"] == f"Bearer {KEY}" and KEY.encode() not in seen[0].content

    @pytest.mark.parametrize("provider", ["gemini", "openai"])
    def test_stream_http_error_is_safe(self, provider):
        transport, _ = capture(httpx.Response(401, text=f"{BODY_ECHO} {KEY}"))
        with pytest.raises(LLMError) as exc:
            list(build_llm_client(make_settings(llm_provider=provider), transport).stream("s", "u"))
        assert "credentials" in str(exc.value) and BODY_ECHO not in str(exc.value) and KEY not in str(exc.value)

    @pytest.mark.parametrize("provider", ["gemini", "openai"])
    def test_stream_without_any_text_is_an_error(self, provider):
        transport, _ = capture(httpx.Response(200, content=sse({"candidates": [], "choices": []}, done=True)))
        with pytest.raises(LLMError):
            list(build_llm_client(make_settings(llm_provider=provider), transport).stream("s", "u"))

    def test_stream_garbage_payload(self):
        transport, _ = capture(httpx.Response(200, content=b"data: {not json\n\n"))
        with pytest.raises(LLMError) as exc:
            list(build_llm_client(make_settings(), transport).stream("s", "u"))
        assert "not json" not in str(exc.value)

    def test_stream_timeout(self):
        def handler(request):
            raise httpx.ReadTimeout("slow", request=request)

        with pytest.raises(LLMError) as exc:
            list(build_llm_client(make_settings(), httpx.MockTransport(handler)).stream("s", "u"))
        assert "too long" in str(exc.value)
