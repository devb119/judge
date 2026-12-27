import asyncio
import json
from collections.abc import Awaitable, Callable
from time import perf_counter

from judge_api.llm.base import (
    Generation,
    GenerationRequest,
    ProviderError,
    ToolExecutor,
    Usage,
    validate_output,
)
from judge_api.rag.chunks import token_count

MockProgram = Callable[[GenerationRequest, ToolExecutor], Awaitable[dict]]
MOCK_MODEL = "judge-fixture-v1"


class MockProvider:
    name = "mock"

    def __init__(self, program: MockProgram) -> None:
        self.program = program

    async def generate(
        self, request: GenerationRequest, execute: ToolExecutor
    ) -> Generation:
        start = perf_counter()
        try:
            async with asyncio.timeout(request.timeout_seconds):
                value = await self.program(request, execute)
        except TimeoutError as exc:
            raise ProviderError(
                "timeout", "Mock generation timed out.", retryable=True
            ) from exc
        if (
            token_count(json.dumps(value, ensure_ascii=False))
            > request.max_output_tokens
        ):
            raise ProviderError(
                "incomplete", "Mock output exceeded the configured budget."
            )
        return Generation(
            validate_output(request, value),
            MOCK_MODEL,
            Usage(),
            round((perf_counter() - start) * 1000),
        )
