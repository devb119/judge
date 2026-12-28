"""The committed frontend contract must match the application."""

from pathlib import Path

from judge_api.openapi import contract

COMMITTED = (
    Path(__file__).resolve().parents[3]
    / "frontend"
    / "src"
    / "api"
    / "generated"
    / "openapi.json"
)


def test_committed_openapi_contract_is_current():
    assert COMMITTED.exists(), "Run python -m judge_api.openapi --output ..."
    assert COMMITTED.read_text("utf-8") == contract(), (
        "frontend/src/api/generated/openapi.json is stale. Run: "
        "python -m judge_api.openapi --output frontend/src/api/generated/openapi.json "
        "&& npm --prefix frontend run api:types"
    )


def test_contract_needs_no_environment(monkeypatch):
    monkeypatch.setenv("JUDGE_CORS_ORIGINS", '["https://example.invalid"]')
    monkeypatch.setenv("JUDGE_LLM_MODEL", "custom-model")
    assert "custom-model" not in contract()
