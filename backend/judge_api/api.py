from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

API_VERSION = "v1"
JURISDICTION = "Queensland, Australia"
PURPOSE = "Human-centred judicial decision support research"

router = APIRouter(prefix=f"/api/{API_VERSION}", tags=["System"])


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


class InfoResponse(BaseModel):
    name: str
    version: str
    api_version: str
    jurisdiction: str
    purpose: str


@router.get("/health")
async def health() -> HealthResponse:
    """Report that the API process is serving requests."""
    return HealthResponse()


@router.get("/info")
async def info(request: Request) -> InfoResponse:
    """Return the public service metadata."""
    return InfoResponse(
        name=request.app.title,
        version=request.app.version,
        api_version=API_VERSION,
        jurisdiction=JURISDICTION,
        purpose=PURPOSE,
    )
