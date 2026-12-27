import asyncio
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from openai import AuthenticationError, BadRequestError, RateLimitError
from pydantic import BaseModel, ConfigDict

from judge_api.llm import openai_provider
from judge_api.llm.base import GenerationRequest, Message, ProviderError, Tool
from judge_api.llm.mock_provider import MockProvider


class Output(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: str


REQUEST = GenerationRequest(
    model="chosen-model",
    instructions="Return structured output.",
    messages=(Message("user", "data"),),
    schema=Output,
    reasoning_effort="low",
)


def response(*, output=(), body='{"answer":"ok"}', status="completed"):
    return SimpleNamespace(
        status=status,
        usage=SimpleNamespace(input_tokens=7, output_tokens=20),
        output=output,
        output_text=body,
        model="provider-model",
    )


def stub(monkeypatch, *results):
    calls = []
    upstream = iter(results)

    class Client:
        def __init__(self, **config):
            assert config["max_retries"] == 2
            self.responses = self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def create(self, **kwargs):
            calls.append({**kwargs, "input": list(kwargs["input"])})
            result = next(upstream)
            if isinstance(result, Exception):
                raise result
            return result

    monkeypatch.setattr(openai_provider, "AsyncOpenAI", Client)
    return calls


async def unused(*args):
    pytest.fail("Unexpected tool execution")


def test_responses_sdk_schema_and_tool_round_trip(monkeypatch):
    call_item = SimpleNamespace(
        type="function_call",
        call_id="c1",
        name="probe",
        arguments='{"answer":"request"}',
        model_dump=lambda **kwargs: {
            "type": "function_call",
            "call_id": "c1",
            "name": "probe",
            "arguments": '{"answer":"request"}',
        },
    )
    calls = stub(monkeypatch, response(output=(call_item,)), response())
    request = replace(
        REQUEST, tools=(Tool("probe", "Read only", Output),), max_tool_calls=1
    )

    async def tool(call):
        assert (call.id, call.name, call.arguments) == (
            "c1",
            "probe",
            '{"answer":"request"}',
        )
        return {"source": "local"}

    result = asyncio.run(
        openai_provider.OpenAIProvider("unused").generate(request, tool)
    )
    assert result.output == Output(answer="ok")
    assert result.model == "provider-model"
    assert result.usage.model_dump() == {
        "input_tokens": 14,
        "output_tokens": 40,
        "requests": 2,
    }
    assert calls[0]["model"] == "chosen-model"
    assert calls[0]["reasoning"] == {"effort": "low"}
    assert calls[0]["text"]["format"]["strict"] is True
    assert calls[0]["tools"][0]["strict"] is True
    assert calls[0]["store"] is False
    assert calls[1]["tools"] == []
    assert calls[1]["max_output_tokens"] == REQUEST.max_output_tokens - 20
    assert calls[1]["input"][-1] == {
        "type": "function_call_output",
        "call_id": "c1",
        "output": '{"source": "local"}',
    }


@pytest.mark.parametrize(
    ("upstream", "code"),
    [
        (response(status="incomplete"), "incomplete"),
        (response(body='{"wrong": true}'), "invalid_output"),
        (
            response(
                output=(
                    SimpleNamespace(
                        type="message", content=[SimpleNamespace(type="refusal")]
                    ),
                )
            ),
            "refusal",
        ),
        (response(output=(SimpleNamespace(type="function_call"),)), "tool_limit"),
    ],
)
def test_failed_response_is_classified(monkeypatch, upstream, code):
    stub(monkeypatch, upstream)
    with pytest.raises(ProviderError) as error:
        asyncio.run(openai_provider.OpenAIProvider("unused").generate(REQUEST, unused))
    assert error.value.code == code
    assert error.value.usage.requests == 1


@pytest.mark.parametrize(
    ("error_class", "status", "code", "retryable"),
    [
        (AuthenticationError, 401, "authentication", False),
        (RateLimitError, 429, "rate_limit", True),
        (BadRequestError, 400, "unsupported", False),
    ],
)
def test_provider_http_errors_are_sanitised(
    monkeypatch, error_class, status, code, retryable
):
    upstream = httpx.Response(
        status, request=httpx.Request("POST", "https://example.test")
    )
    stub(monkeypatch, error_class("secret diagnostic", response=upstream, body=None))
    with pytest.raises(ProviderError) as error:
        asyncio.run(openai_provider.OpenAIProvider("unused").generate(REQUEST, unused))
    assert error.value.code == code
    assert error.value.retryable is retryable
    assert "secret" not in str(error.value)


def test_mock_validation_timeout_and_cancellation():
    async def invalid(request, execute):
        return {"wrong": True}

    async def slow(request, execute):
        await asyncio.sleep(10)
        return {"answer": "late"}

    async def cancel():
        task = asyncio.create_task(MockProvider(slow).generate(REQUEST, unused))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    with pytest.raises(ProviderError, match="structured validation"):
        asyncio.run(MockProvider(invalid).generate(REQUEST, unused))
    with pytest.raises(ProviderError) as error:
        asyncio.run(
            MockProvider(slow).generate(replace(REQUEST, timeout_seconds=0.01), unused)
        )
    assert error.value.code == "timeout"
    asyncio.run(cancel())


def test_responses_does_not_continue_tools_without_reported_budget(monkeypatch):
    incomplete = response(output=(SimpleNamespace(type="function_call", name="probe"),))
    incomplete.usage = None
    calls = stub(monkeypatch, incomplete)
    request = replace(
        REQUEST, tools=(Tool("probe", "Read only", Output),), max_tool_calls=1
    )
    with pytest.raises(ProviderError) as error:
        asyncio.run(openai_provider.OpenAIProvider("unused").generate(request, unused))
    assert error.value.code == "incomplete"
    assert len(calls) == 1
