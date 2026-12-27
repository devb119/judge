import asyncio
import json
from time import perf_counter

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    PermissionDeniedError,
    RateLimitError,
    pydantic_function_tool,
)

from judge_api.llm.base import (
    Call,
    Generation,
    GenerationRequest,
    ProviderError,
    ToolExecutor,
    Usage,
    validate_output,
)


def classify(exc: Exception) -> ProviderError:
    if isinstance(exc, (APITimeoutError, TimeoutError)):
        return ProviderError("timeout", "Generation timed out.", retryable=True)
    if isinstance(exc, (AuthenticationError, PermissionDeniedError)):
        return ProviderError(
            "authentication", "Provider credentials or access were rejected."
        )
    if isinstance(exc, RateLimitError):
        return ProviderError(
            "rate_limit", "The provider rate limit was reached.", retryable=True
        )
    if (
        isinstance(exc, APIConnectionError)
        or isinstance(exc, APIStatusError)
        and exc.status_code >= 500
    ):
        return ProviderError(
            "unavailable", "The provider is unavailable.", retryable=True
        )
    return ProviderError(
        "unsupported", "The provider rejected the model, schema, or configuration."
    )


class OpenAIProvider:
    name = "openai"

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    async def generate(
        self, request: GenerationRequest, execute: ToolExecutor
    ) -> Generation:
        start = perf_counter()
        usage = Usage()
        if not request.model.strip() or not self.api_key.strip():
            raise ProviderError("configuration", "Set an OpenAI model and API key.")
        authorised = {tool.name for tool in request.tools}
        turns = [
            {"role": message.role, "content": message.content}
            for message in request.messages
        ]
        tools = [
            {
                "type": "function",
                **pydantic_function_tool(
                    tool.arguments,
                    name=tool.name,
                    description=tool.description,
                )["function"],
            }
            for tool in request.tools
        ]
        schema = pydantic_function_tool(request.schema)["function"]["parameters"]
        config = (
            {"reasoning": {"effort": request.reasoning_effort}}
            if request.reasoning_effort
            else {}
        )
        calls = 0
        try:
            async with (
                asyncio.timeout(request.timeout_seconds),
                AsyncOpenAI(
                    api_key=self.api_key,
                    base_url="https://api.openai.com/v1",
                    max_retries=2,
                    timeout=min(20, request.timeout_seconds),
                ) as client,
            ):
                while True:
                    remaining = request.max_output_tokens - (usage.output_tokens or 0)
                    if remaining < 16:
                        raise ProviderError(
                            "incomplete", "Generation exhausted its output budget."
                        )
                    usage.requests += 1
                    response = await client.responses.create(
                        model=request.model,
                        instructions=request.instructions,
                        input=turns,
                        text={
                            "format": {
                                "type": "json_schema",
                                "name": request.schema.__name__,
                                "schema": schema,
                                "strict": True,
                            }
                        },
                        tools=tools if calls < request.max_tool_calls else [],
                        parallel_tool_calls=False,
                        store=False,
                        include=["reasoning.encrypted_content"],
                        max_output_tokens=remaining,
                        **config,
                    )
                    if response.usage is not None:
                        usage.input_tokens = (
                            usage.input_tokens or 0
                        ) + response.usage.input_tokens
                        usage.output_tokens = (
                            usage.output_tokens or 0
                        ) + response.usage.output_tokens
                        if usage.output_tokens > request.max_output_tokens:
                            raise ProviderError(
                                "incomplete", "Generation exceeded its output budget."
                            )
                    if response.status != "completed":
                        raise ProviderError(
                            "incomplete", "Provider did not complete the response."
                        )
                    if any(
                        part.type == "refusal"
                        for item in response.output
                        if item.type == "message"
                        for part in item.content
                    ):
                        raise ProviderError(
                            "refusal", "The provider declined to generate an output."
                        )
                    requested = [
                        item for item in response.output if item.type == "function_call"
                    ]
                    if not requested:
                        return Generation(
                            validate_output(request, response.output_text),
                            response.model,
                            usage,
                            round((perf_counter() - start) * 1000),
                        )
                    calls += len(requested)
                    if calls > request.max_tool_calls:
                        raise ProviderError(
                            "tool_limit", "Provider exceeded the tool call limit."
                        )
                    if any(item.name not in authorised for item in requested):
                        raise ProviderError(
                            "tool_denied", "Provider requested an unauthorised tool."
                        )
                    if response.usage is None:
                        raise ProviderError(
                            "incomplete", "Tool continuation requires reported usage."
                        )
                    turns.extend(
                        item.model_dump(mode="json", exclude_none=True)
                        for item in response.output
                    )
                    for item in requested:
                        output = await execute(
                            Call(item.call_id, item.name, item.arguments)
                        )
                        turns.append(
                            {
                                "type": "function_call_output",
                                "call_id": item.call_id,
                                "output": json.dumps(output, ensure_ascii=False),
                            }
                        )
        except ProviderError as exc:
            exc.usage = usage
            raise
        except (APIStatusError, APIConnectionError, TimeoutError) as exc:
            error = classify(exc)
            error.usage = usage
            raise error from exc
