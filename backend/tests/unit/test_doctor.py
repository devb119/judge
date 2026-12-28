"""The environment doctor is read-only and never prints secret values."""

import json

from judge_api import doctor


def test_doctor_reports_json_without_secrets(monkeypatch, capsys):
    token = "doctor-test-token-0123456789-abcdef"
    key = "sk-doctor-test-key-never-printed"
    monkeypatch.setenv("JUDGE_EXECUTION_TOKEN", token)
    monkeypatch.setenv("JUDGE_LLM_OPENAI_API_KEY", key)
    monkeypatch.delenv("JUDGE_DB_PASSWORD", raising=False)
    original = doctor.Settings
    monkeypatch.setattr(doctor, "Settings", lambda: original(_env_file=None))
    status = doctor.main(["--json"])
    out = capsys.readouterr().out
    assert token not in out and key not in out
    result = json.loads(out)
    checks = {c["name"]: c for c in result["checks"]}
    assert checks["settings"]["details"]["set"]["execution_token"] is True
    assert checks["settings"]["details"]["set"]["llm_openai_api_key"] is True
    assert checks["settings"]["details"]["set"]["db_password"] is False
    # Without a password the database is skipped, not contacted.
    assert checks["database"]["status"] == "skip"
    assert checks["benchmarks"]["status"] == "ok"
    assert checks["openapi"]["status"] == "ok"
    assert result["overall"] in {"ok", "warn"}
    assert status == 0


def test_invalid_settings_fail_without_echoing_values(monkeypatch, capsys):
    bad = "short-secret"
    monkeypatch.setenv("JUDGE_EXECUTION_TOKEN", bad)
    original = doctor.Settings
    monkeypatch.setattr(doctor, "Settings", lambda: original(_env_file=None))
    status = doctor.main(["--json"])
    out = capsys.readouterr().out
    assert bad not in out
    result = json.loads(out)
    settings = next(c for c in result["checks"] if c["name"] == "settings")
    assert settings["status"] == "fail"
    assert settings["details"]["invalid"][0]["field"] == "execution_token"
    assert status == 1


def test_report_fails_when_any_check_fails():
    result = doctor.report(
        [doctor.Check("a", "ok", "fine"), doctor.Check("b", "fail", "broken")]
    )
    assert result["overall"] == "fail"


def test_settings_errors_never_echo_rejected_values(monkeypatch):
    import pytest
    from pydantic import ValidationError

    from judge_api.settings import Settings

    monkeypatch.setenv("JUDGE_EXECUTION_TOKEN", "short-secret-value")
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)
    assert "short-secret-value" not in str(error.value)
