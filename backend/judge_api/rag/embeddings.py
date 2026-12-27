import re
from asyncio import timeout
from collections import Counter
from dataclasses import asdict, dataclass
from hashlib import blake2b
from math import isfinite, sqrt
from typing import Protocol

from openai import APIError, AsyncOpenAI

from judge_api.settings import Settings


class EmbeddingError(ValueError):
    pass


@dataclass(frozen=True)
class Space:
    provider: str
    model: str
    dimension: int
    configuration: str

    def fields(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class EmbeddingBatch:
    vectors: list[list[float]]
    input_tokens: int | None


class Provider(Protocol):
    space: Space

    async def embed(self, inputs: list[str]) -> EmbeddingBatch: ...


def configured_space(settings: Settings, provider: str) -> Space | None:
    if provider == "mock":
        return Space(
            "mock",
            "blake2b-word-buckets",
            settings.rag_mock_dimensions,
            "word-count-v1",
        )
    if provider == "openai":
        return Space(
            "openai",
            settings.rag_openai_model,
            settings.rag_openai_dimensions,
            "float-v1",
        )
    return None


def validate_batch(inputs: list[str]) -> None:
    sizes = [len(value.encode("utf-8")) for value in inputs]
    if not sizes or len(sizes) > 64 or any(not value.strip() for value in inputs):
        raise EmbeddingError("Expected 1 to 64 nonempty embedding inputs")
    # A byte-level BPE encoding cannot emit more tokens than the input has UTF-8 bytes.
    if max(sizes) > 8191 or sum(sizes) > 280_000:
        raise EmbeddingError("Embedding input exceeds the conservative token bound")


def checked_vectors(
    vectors: list[list[float]], count: int, space: Space
) -> list[list[float]]:
    if len(vectors) != count or any(
        len(vector) != space.dimension
        or not all(isfinite(x) for x in vector)
        or not any(vector)
        for vector in vectors
    ):
        raise EmbeddingError(
            "Embedding response does not match the configured vector space"
        )
    return vectors


class MockProvider:
    def __init__(self, space: Space) -> None:
        self.space = space

    async def embed(self, inputs: list[str]) -> EmbeddingBatch:
        validate_batch(inputs)
        vectors = []
        for value in inputs:
            vector = [0.0] * self.space.dimension
            for word, count in Counter(
                re.findall(r"\w+", value.casefold()) or [value]
            ).items():
                key = int.from_bytes(blake2b(word.encode(), digest_size=8).digest())
                vector[key % self.space.dimension] += sqrt(count)
            length = sqrt(sum(x * x for x in vector))
            vectors.append([x / length for x in vector])
        return EmbeddingBatch(vectors, None)


class OpenAIProvider:
    def __init__(self, space: Space, key: str) -> None:
        if space.model == "text-embedding-3-small" and space.dimension > 1536:
            raise EmbeddingError(
                "text-embedding-3-small supports up to 1536 dimensions"
            )
        self.space = space
        self.key = key

    async def embed(self, inputs: list[str]) -> EmbeddingBatch:
        validate_batch(inputs)
        try:
            async with (
                timeout(45),
                AsyncOpenAI(
                    api_key=self.key,
                    timeout=20,
                    max_retries=2,
                    base_url="https://api.openai.com/v1",
                ) as client,
            ):
                response = await client.embeddings.create(
                    input=inputs,
                    model=self.space.model,
                    dimensions=self.space.dimension,
                    encoding_format="float",
                )
        except (APIError, TimeoutError) as exc:
            raise EmbeddingError(
                f"OpenAI embeddings unavailable ({type(exc).__name__})"
            ) from exc
        rows = sorted(response.data, key=lambda row: row.index)
        if response.model != self.space.model or [row.index for row in rows] != list(
            range(len(inputs))
        ):
            raise EmbeddingError("OpenAI returned unexpected model or batch indices")
        vectors = checked_vectors(
            [row.embedding for row in rows], len(inputs), self.space
        )
        return EmbeddingBatch(vectors, response.usage.prompt_tokens)


def make_provider(settings: Settings, space: Space) -> Provider:
    if space.provider == "mock":
        return MockProvider(space)
    if space.provider == "openai" and settings.rag_openai_api_key:
        return OpenAIProvider(space, settings.rag_openai_api_key.get_secret_value())
    raise EmbeddingError("OpenAI embeddings require JUDGE_RAG_OPENAI_API_KEY")
