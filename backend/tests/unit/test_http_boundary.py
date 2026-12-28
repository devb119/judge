"""Phase 8 HTTP hardening: CORS, proxy safety, host and origin checks, errors."""

from fastapi.testclient import TestClient
from phase7_support import client, new_case

API = "/api/v1"

ORIGIN = "http://localhost:5173"
TOKEN = "t" * 32


def local(api, **kwargs) -> TestClient:
    return TestClient(
        api.app_ref,
        client=kwargs.pop("peer", ("127.0.0.1", 4000)),
        base_url=kwargs.pop("base_url", "http://localhost"),
        **kwargs,
    )


def test_preflight_allows_frontend_headers_including_the_token():
    with client(workflow_worker_enabled=False) as api:
        response = api.options(
            f"{API}/cases/x/runs",
            headers={
                "Origin": ORIGIN,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": (
                    "content-type,idempotency-key,x-judge-execution-token"
                ),
            },
        )
        assert response.status_code == 200
        allowed = response.headers["access-control-allow-headers"].lower()
        for header in ("content-type", "idempotency-key", "x-judge-execution-token"):
            assert header in allowed
        assert response.headers["access-control-allow-origin"] == ORIGIN
        assert "access-control-allow-credentials" not in response.headers

        stream = api.options(
            f"{API}/runs/x/stream",
            headers={
                "Origin": ORIGIN,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": (
                    "last-event-id,x-judge-execution-token"
                ),
            },
        )
        assert stream.status_code == 200


def test_preflight_rejects_unlisted_origins():
    with client(workflow_worker_enabled=False) as api:
        response = api.options(
            f"{API}/cases",
            headers={
                "Origin": "https://attacker.example",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "x-judge-execution-token",
            },
        )
        assert response.status_code == 400
        assert "access-control-allow-origin" not in response.headers


def test_cors_exposes_frontend_response_headers():
    with client(workflow_worker_enabled=False) as api:
        case = new_case(api)
        response = api.post(
            f"{API}/cases/{case['id']}/runs",
            json={"config": {}},
            headers={"Origin": ORIGIN, "Idempotency-Key": "cors-1"},
        )
        assert response.status_code == 202
        exposed = response.headers["access-control-expose-headers"].lower()
        for header in (
            "location",
            "idempotent-replayed",
            "x-report-sha256",
            "retry-after",
            "content-disposition",
        ):
            assert header in exposed


def test_forwarded_clients_cannot_borrow_a_loopback_proxy():
    """A dev proxy on a public interface forwards remote clients from loopback."""
    with client(workflow_worker_enabled=False, environment="development") as api:
        proxy = local(api)
        assert proxy.get(f"{API}/cases").status_code == 200
        assert (
            proxy.get(
                f"{API}/cases", headers={"X-Forwarded-For": "127.0.0.1"}
            ).status_code
            == 200
        )
        for headers in (
            {"X-Forwarded-For": "203.0.113.7"},
            {"X-Forwarded-For": "127.0.0.1, 203.0.113.7"},
            {"X-Real-IP": "198.51.100.2"},
            {"Forwarded": 'for="[2001:db8::1]:443";proto=https'},
            {"Forwarded": "for=unknown"},
        ):
            response = proxy.get(f"{API}/cases", headers=headers)
            assert response.status_code == 403, headers
            assert response.json()["code"] == "local_only"
        # Health stays public and unaffected.
        assert (
            proxy.get(
                f"{API}/health", headers={"X-Forwarded-For": "203.0.113.7"}
            ).status_code
            == 200
        )


def test_token_still_admits_a_forwarded_client():
    with client(
        workflow_worker_enabled=False, environment="development", execution_token=TOKEN
    ) as api:
        proxy = local(api)
        headers = {"X-Forwarded-For": "203.0.113.7"}
        denied = proxy.get(f"{API}/cases", headers=headers)
        assert denied.status_code == 401
        assert denied.json()["code"] == "token_required"
        allowed = proxy.get(
            f"{API}/cases", headers={**headers, "X-Judge-Execution-Token": TOKEN}
        )
        assert allowed.status_code == 200
        wrong = proxy.get(
            f"{API}/cases", headers={**headers, "X-Judge-Execution-Token": "x" * 32}
        )
        assert wrong.status_code == 401


def test_foreign_host_names_are_refused():
    with client(workflow_worker_enabled=False, environment="development") as api:
        rebound = local(api, base_url="http://attacker.example:8000")
        response = rebound.get(f"{API}/cases")
        assert response.status_code == 403
        assert response.json()["code"] == "host_not_allowed"
        for base in ("http://127.0.0.1:8000", "http://[::1]:8000", "http://backend"):
            assert local(api, base_url=base).get(f"{API}/cases").status_code == 200


def test_cross_site_state_changes_are_refused():
    with client(workflow_worker_enabled=False) as api:
        case = new_case(api)
        hostile = api.post(
            f"{API}/cases/{case['id']}/archive",
            headers={"Origin": "https://attacker.example"},
        )
        assert hostile.status_code == 403
        assert hostile.json()["code"] == "origin_not_allowed"
        assert api.get(f"{API}/cases/{case['id']}").json()["status"] == "active"
        # Reads are protected by CORS, not refused; the frontend origin is allowed.
        assert (
            api.get(
                f"{API}/cases", headers={"Origin": "https://attacker.example"}
            ).status_code
            == 200
        )
        ok = api.post(f"{API}/cases/{case['id']}/archive", headers={"Origin": ORIGIN})
        assert ok.status_code == 200


def test_errors_carry_codes_without_echoing_submitted_values():
    secret = "CONFIDENTIAL-EVIDENCE-TEXT-123"
    with client(workflow_worker_enabled=False) as api:
        response = api.post(
            f"{API}/cases",
            json={"title": "x", "classification": secret, "unexpected": secret},
        )
        assert response.status_code == 422
        body = response.json()
        assert body["code"] == "validation_error"
        assert secret not in response.text
        assert {tuple(item["loc"]) for item in body["detail"]} >= {
            ("body", "classification"),
            ("body", "unexpected"),
        }
        assert all(set(item) == {"loc", "msg", "type"} for item in body["detail"])

        missing = api.get(f"{API}/no-such-route")
        assert missing.status_code == 404 and missing.json()["code"] == "not_found"
        method = api.put(f"{API}/health")
        assert method.status_code == 405
        assert method.json()["code"] == "method_not_allowed"
        deletion = api.delete(f"{API}/cases/{new_case(api)['id']}")
        assert deletion.status_code == 403
        assert deletion.json()["code"] == "deletion_disabled"


def test_unexpected_errors_are_generic(monkeypatch):
    with client(workflow_worker_enabled=False) as api:

        async def broken(*args, **kwargs):
            raise RuntimeError("database password=hunter2 leaked")

        monkeypatch.setattr(api.store, "list_cases", broken)
        safe = TestClient(api.app_ref, raise_server_exceptions=False)
        response = safe.get(f"{API}/cases")
        assert response.status_code == 500
        assert response.json() == {
            "detail": "An unexpected server error occurred.",
            "code": "internal_error",
        }
