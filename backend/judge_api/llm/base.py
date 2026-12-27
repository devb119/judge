from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, ValidationError

ErrorCode = Literal[
    "configuration",
    "authentication",
    "rate_limit",
    "timeout",
    "unavailable",
    "unsupported",
    "invalid_output",
    "refusal",
    "incomplete",
    "tool_limit",
    "tool_denied",
    "invalid_input",
    "grounding",
    "cancelled",
    "budget",
    "internal",
]


@dataclass(frozen=True)
class Message:
    role: Literal["user", "developer", "assistant"]
    content: str


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    arguments: type[BaseModel]


@dataclass(frozen=True)
class Call:
    id: str
    name: str
    arguments: str


ToolExecutor = Callable[[Call], Awaitable[dict]]


@dataclass(frozen=True)
class GenerationRequest:
    model: str
    instructions: str
    messages: tuple[Message, ...]
    schema: type[BaseModel]
    tools: tuple[Tool, ...] = ()
    max_tool_calls: int = 0
    max_output_tokens: int = 1500
    timeout_seconds: float = 45
    reasoning_effort: str | None = None


class Usage(BaseModel):
    input_tokens: int | None = None
    output_tokens: int | None = None
    requests: int = 0


@dataclass(frozen=True)
class Generation:
    output: BaseModel
    model: str
    usage: Usage
    duration_ms: int


class ProviderError(Exception):
    def __init__(
        self, code: ErrorCode, message: str, *, retryable: bool = False
    ) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.usage = Usage()


class Provider(Protocol):
    name: str

    async def generate(
        self, request: GenerationRequest, execute: ToolExecutor
    ) -> Generation: ...


def validate_output(request: GenerationRequest, value: dict | str) -> BaseModel:
    try:
        if isinstance(value, str):
            return request.schema.model_validate_json(value)
        return request.schema.model_validate(value)
    except ValidationError as exc:
        raise ProviderError(
            "invalid_output", "Provider output failed structured validation."
        ) from exc
