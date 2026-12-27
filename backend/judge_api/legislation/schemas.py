from dataclasses import dataclass
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict


class CrossReference(BaseModel):
    label: str
    target_anchor: str


class ProvisionContent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    path: str
    parent_path: str | None
    kind: str
    number: str | None
    heading: str | None
    text: str
    source_anchor: str | None
    position: int
    status: Literal["present", "repealed", "omitted", "expired"]
    references: list[CrossReference]


@dataclass(frozen=True)
class ParsedAct:
    title: str
    official_id: str
    official_version_id: str | None
    effective_from: date | None
    effective_to: date | None
    provisions: list[ProvisionContent]
    warnings: list[str]
