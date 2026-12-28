"""Versioned provider price tables and conservative cost estimates.

JUDGE ships no provider prices. A researcher supplies a price table with its
currency, effective date and source; without one, costs are ``unknown``,
never zero. Three usage bases are kept apart: ``reported`` (provider usage
fields), ``estimated`` (local token estimates) and ``billed`` (only from an
invoice the researcher imports; never inferred).
"""

import json
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import Field

from judge_api.agents.schemas import Contract


class ModelPrice(Contract):
    input_per_million: float = Field(ge=0, le=10_000)
    output_per_million: float = Field(ge=0, le=10_000)
    cached_input_per_million: float | None = Field(default=None, ge=0, le=10_000)
    embedding_per_million: float | None = Field(default=None, ge=0, le=10_000)


class PriceTable(Contract):
    pricing_version: str = Field(min_length=1, max_length=60)
    provider: Literal["openai"]
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    effective_date: date
    source: str = Field(min_length=3, max_length=500)
    retrieved_on: date
    models: dict[str, ModelPrice] = Field(min_length=1, max_length=50)
    note: str | None = Field(default=None, max_length=600)


class CostEstimate(Contract):
    basis: Literal["offline-no-charge", "estimated-from-pricing", "unknown"]
    amount: float | None
    currency: str | None
    pricing_version: str | None
    note: str


def load_price_table(path: Path) -> PriceTable:
    return PriceTable.model_validate(json.loads(path.read_text(encoding="utf-8")))


def estimate(
    provider: str,
    model: str | None,
    input_tokens: int,
    output_tokens: int,
    table: PriceTable | None,
) -> CostEstimate:
    if provider == "mock":
        return CostEstimate(
            basis="offline-no-charge",
            amount=0.0,
            currency=None,
            pricing_version=None,
            note="The mock provider makes no remote requests.",
        )
    price = table.models.get(model or "") if table else None
    if table is None or price is None:
        return CostEstimate(
            basis="unknown",
            amount=None,
            currency=table.currency if table else None,
            pricing_version=table.pricing_version if table else None,
            note="No price is configured for this model; cost is unknown.",
        )
    amount = (
        input_tokens * price.input_per_million
        + output_tokens * price.output_per_million
    ) / 1_000_000
    return CostEstimate(
        basis="estimated-from-pricing",
        amount=round(amount, 6),
        currency=table.currency,
        pricing_version=table.pricing_version,
        note=f"Estimate from the researcher-supplied price table effective "
        f"{table.effective_date} ({table.source}); not a billed amount.",
    )
