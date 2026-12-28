"""Phase 7 case management, immutable revisions and evidence (offline).

These tests use the in-memory store test double. The PostgreSQL store is
covered by tests/integration/test_case_store_postgres.py.
"""

import asyncio
import copy

import pytest
from fastapi.testclient import TestClient
from memory_store import MemoryStore
from phase7_support import client, dossier_json, new_case

from judge_api.agents.handoff import dossier_fingerprint
from judge_api.agents.schemas import Dossier
from judge_api.cases.revisions import (
    RevisionRejected,
    evidence_hash,
    prepare_revision,
    remove_evidence,
)
from judge_api.cases.schemas import CaseCreate, RevisionCreate
from judge_api.persistence.store import Conflict

API = "/api/v1"


@pytest.fixture
def api():
    with client(workflow_worker_enabled=False) as test_client:
        yield test_client


def test_create_case_with_initial_revision(api):
    dossier = dossier_json()
    case = new_case(api, dossier)

    assert case["classification"] == "fictional"
    assert case["research_use"] == "public-research"
    assert case["status"] == "active"
    assert case["revision_count"] == 1
    current = case["current_revision"]
    assert current["number"] == 1
    # The fingerprint is computed server-side from the validated dossier.
    expected = dossier_fingerprint(Dossier.model_validate(dossier))
    assert current["dossier_fingerprint"] == expected
    assert current["schema_version"] == "dossier-1.0"
    assert current["changes"]["evidence_added"] == [
        e["id"] for e in dossier["evidence"]
    ]

    detail = api.get(f"{API}/cases/{case['id']}").json()
    assert detail == case


def test_caller_fingerprints_and_unknown_fields_are_rejected(api):
    case = new_case(api)
    dossier = dossier_json()
    response = api.post(
        f"{API}/cases/{case['id']}/revisions",
        json={
            "dossier": dossier,
            "base_revision_id": case["current_revision_id"],
            "dossier_fingerprint": "0" * 64,
        },
    )
    assert response.status_code == 422


def test_invalid_dossiers_are_rejected(api):
    dossier = dossier_json()
    dossier["disputed_claims"] = [
        {"issue": "Who held the lantern?", "supporting": ["E-999"], "contradicting": []}
    ]
    response = api.post(
        f"{API}/cases",
        json={"title": "Broken", "initial_revision": {"dossier": dossier}},
    )
    assert response.status_code == 422
    assert api.get(f"{API}/cases").json()["total"] == 0


@pytest.mark.parametrize(
    ("classification", "research_use", "change", "status"),
    [
        ("fictional", "local-research", {"public_research": True}, 422),
        ("real", None, {"kind": "fictional"}, 422),
        (
            "offline-benchmark",
            "restricted",
            {
                "kind": "offline-benchmark",
                "benchmark_authorised": True,
                "public_research": False,
            },
            422,
        ),
    ],
)
def test_dossier_must_match_case_classification(
    api, classification, research_use, change, status
):
    dossier = dossier_json() | {"public_research": False} | change
    body = {
        "title": "Mismatch",
        "classification": classification,
        "initial_revision": {"dossier": dossier},
    }
    if research_use:
        body["research_use"] = research_use
    response = api.post(f"{API}/cases", json=body)
    assert response.status_code == status, response.text


def test_real_cases_are_restricted(api):
    response = api.post(
        f"{API}/cases",
        json={
            "title": "Real",
            "classification": "real",
            "research_use": "public-research",
        },
    )
    assert response.status_code == 422
    created = api.post(f"{API}/cases", json={"title": "Real", "classification": "real"})
    assert created.json()["research_use"] == "restricted"


def test_metadata_updates_use_optimistic_concurrency(api):
    case = new_case(api)
    url = f"{API}/cases/{case['id']}"
    updated = api.patch(url, json={"version": 1, "title": "Renamed matter"})
    assert updated.status_code == 200
    assert updated.json()["version"] == 2

    stale = api.patch(url, json={"version": 1, "description": "lost update"})
    assert stale.status_code == 409
    assert stale.json()["code"] == "version_conflict"
    assert stale.json()["context"]["current_version"] == 2

    fixed = api.patch(url, json={"version": 2, "classification": "real"})
    assert fixed.status_code == 409
    assert fixed.json()["code"] == "classification_fixed"

    # Research use cannot fall below what the current revision declares.
    downgrade = api.patch(url, json={"version": 2, "research_use": "local-research"})
    assert downgrade.status_code == 409
    assert downgrade.json()["code"] == "research_use_conflict"


def test_archive_and_restore(api):
    case = new_case(api)
    url = f"{API}/cases/{case['id']}"
    archived = api.post(f"{url}/archive").json()
    assert archived["status"] == "archived"
    assert archived["archived_at"] is not None

    blocked = api.post(
        f"{url}/revisions",
        json={
            "dossier": dossier_json(),
            "base_revision_id": case["current_revision_id"],
        },
    )
    assert blocked.status_code == 409
    assert (
        api.patch(url, json={"version": archived["version"], "title": "x"}).status_code
        == 409
    )
    assert api.post(f"{url}/archive").json()["status"] == "archived"  # idempotent

    restored = api.post(f"{url}/restore").json()
    assert restored["status"] == "active"
    assert restored["archived_at"] is None


def test_case_listing_filters_and_pagination(api):
    for index in range(5):
        new_case(api, title=f"Matter {index}")
    api.post(f"{API}/cases", json={"title": "Real matter", "classification": "real"})

    page = api.get(f"{API}/cases", params={"limit": 2}).json()
    assert page["total"] == 6
    assert len(page["items"]) == 2
    second = api.get(f"{API}/cases", params={"limit": 2, "offset": 2}).json()
    assert {c["id"] for c in page["items"]}.isdisjoint(c["id"] for c in second["items"])

    real = api.get(f"{API}/cases", params={"classification": "real"}).json()
    assert [c["title"] for c in real["items"]] == ["Real matter"]
    found = api.get(f"{API}/cases", params={"q": "matter 3"}).json()
    assert [c["title"] for c in found["items"]] == ["Matter 3"]
    assert "description" not in page["items"][0]  # summaries only
    assert api.get(f"{API}/cases", params={"limit": 501}).status_code == 422


def test_revisions_are_immutable_and_preserve_evidence_identity(api):
    case = new_case(api)
    url = f"{API}/cases/{case['id']}"
    first_id = case["current_revision_id"]
    first = api.get(f"{url}/revisions/{first_id}").json()
    first_evidence = api.get(f"{url}/revisions/{first_id}/evidence").json()

    changed = copy.deepcopy(first["dossier"])
    changed["evidence"][0]["excerpt"] = "An amended fictional excerpt."
    removed = changed["evidence"].pop()
    changed["evidence"].append(
        {
            "id": "E-NEW",
            "kind": "testimony",
            "label": "Invented witness",
            "source": "Fictional statement",
            "excerpt": "The invented witness saw nothing unusual.",
        }
    )
    changed["disputed_claims"] = [
        d
        for d in changed["disputed_claims"]
        if removed["id"] not in d["supporting"] + d["contradicting"]
    ]
    response = api.post(
        f"{url}/revisions",
        json={
            "dossier": changed,
            "base_revision_id": first_id,
            "summary": "Amended excerpt",
            "evidence_metadata": {
                "E-NEW": {
                    "source_date": "2026-12-01",
                    "provenance": {"supplied_by": "fixture"},
                }
            },
        },
    )
    assert response.status_code == 201, response.text
    second = response.json()["revision"]
    assert second["number"] == 2
    assert second["parent_revision_id"] == first_id
    edited_id = first["dossier"]["evidence"][0]["id"]
    assert second["changes"]["evidence_modified"] == [edited_id]
    assert second["changes"]["evidence_added"] == ["E-NEW"]
    assert second["changes"]["evidence_removed"] == [removed["id"]]
    assert second["dossier_fingerprint"] != first["dossier_fingerprint"]

    evidence = {
        e["evidence_id"]: e
        for e in api.get(f"{url}/revisions/{second['id']}/evidence").json()
    }
    assert evidence[edited_id]["change"] == "modified"
    assert evidence[edited_id]["first_revision_number"] == 1
    assert evidence[edited_id]["content_revision_number"] == 2
    assert evidence["E-NEW"]["provenance"] == {"supplied_by": "fixture"}
    assert evidence["E-NEW"]["source_date"] == "2026-12-01"
    assert evidence["E-NEW"]["origin"] == "supplied"
    unchanged = [e for e in evidence.values() if e["change"] == "unchanged"]
    assert all(e["content_revision_number"] == 1 for e in unchanged)

    # The first revision is unchanged in every respect.
    assert api.get(f"{url}/revisions/{first_id}").json() == first
    assert api.get(f"{url}/revisions/{first_id}/evidence").json() == first_evidence
    history = api.get(f"{url}/revisions").json()
    assert [r["number"] for r in history] == [2, 1]


def test_identical_and_stale_revisions(api):
    case = new_case(api)
    url = f"{API}/cases/{case['id']}/revisions"
    current = case["current_revision_id"]
    dossier = dossier_json()

    same = api.post(url, json={"dossier": dossier, "base_revision_id": current})
    assert same.status_code == 200
    assert same.json()["created"] is False
    assert same.json()["revision"]["id"] == current

    changed = dossier | {"legal_questions": ["What does the invented charge require?"]}
    second = api.post(url, json={"dossier": changed, "base_revision_id": current})
    assert second.status_code == 201
    # A retry of the same change with the old base is answered idempotently.
    retry = api.post(url, json={"dossier": changed, "base_revision_id": current})
    assert retry.status_code == 200
    assert retry.json()["revision"]["id"] == second.json()["revision"]["id"]

    stale = api.post(
        url,
        json={
            "dossier": dossier | {"legal_questions": []},
            "base_revision_id": current,
        },
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "stale_revision"
    assert (
        stale.json()["context"]["current_revision_id"]
        == second.json()["revision"]["id"]
    )
    assert api.get(f"{API}/cases/{case['id']}").json()["revision_count"] == 2


def test_concurrent_revision_creation_is_serialised():
    store = MemoryStore()

    async def scenario():
        dossier = Dossier.model_validate(dossier_json())
        case = await store.create_case(
            CaseCreate(
                title="Concurrent",
                research_use="public-research",
                initial_revision=RevisionCreate(dossier=dossier),
            )
        )
        base = case.current_revision_id

        async def revise(question):
            data = dossier.model_dump(mode="json") | {"legal_questions": [question]}
            return await store.create_revision(
                case.id,
                RevisionCreate(
                    dossier=Dossier.model_validate(data), base_revision_id=base
                ),
                "api",
            )

        results = await asyncio.gather(
            revise("First question?"),
            revise("Second question?"),
            return_exceptions=True,
        )
        revisions = await store.list_revisions(case.id)
        return results, revisions

    results, revisions = asyncio.run(scenario())
    assert sum(not isinstance(r, Exception) for r in results) == 1
    assert sum(isinstance(r, Conflict) for r in results) == 1
    assert [r.number for r in revisions] == [2, 1]


def test_evidence_mutations_create_new_revisions(api):
    case = new_case(api)
    url = f"{API}/cases/{case['id']}"
    base = case["current_revision_id"]
    item = {
        "id": "E-ADD",
        "kind": "physical_record",
        "label": "Invented photograph",
        "source": "Fictional exhibit log",
        "excerpt": "A photograph of an invented lantern stand.",
    }
    added = api.post(f"{url}/evidence", json={"base_revision_id": base, "item": item})
    assert added.status_code == 201
    second = added.json()["revision"]
    assert second["source"] == "evidence-edit"
    assert second["changes"]["evidence_added"] == ["E-ADD"]

    duplicate = api.post(
        f"{url}/evidence", json={"base_revision_id": second["id"], "item": item}
    )
    assert duplicate.status_code == 422

    edited = api.put(
        f"{url}/evidence/E-ADD",
        json={
            "base_revision_id": second["id"],
            "item": item | {"excerpt": "A corrected invented photograph."},
            "metadata": {"provenance": {"note": "corrected"}},
        },
    )
    assert edited.status_code == 201
    third = edited.json()["revision"]
    record = api.get(f"{url}/revisions/{third['id']}/evidence/E-ADD").json()
    assert record["change"] == "modified"
    assert record["first_revision_number"] == 2
    assert (
        record["content_sha256"]
        != api.get(f"{url}/revisions/{second['id']}/evidence/E-ADD").json()[
            "content_sha256"
        ]
    )

    mismatch = api.put(
        f"{url}/evidence/E-OTHER", json={"base_revision_id": third["id"], "item": item}
    )
    assert mismatch.status_code == 422
    removed = api.post(
        f"{url}/evidence/E-ADD/remove", json={"base_revision_id": third["id"]}
    )
    assert removed.status_code == 201
    fourth = removed.json()["revision"]
    assert fourth["changes"]["evidence_removed"] == ["E-ADD"]
    missing = api.get(f"{url}/revisions/{fourth['id']}/evidence/E-ADD")
    assert missing.status_code == 404
    # Historical revisions still contain it.
    assert api.get(f"{url}/revisions/{third['id']}/evidence/E-ADD").status_code == 200

    # Retrying the same removal is answered with the current revision.
    retry = api.post(
        f"{url}/evidence/E-ADD/remove", json={"base_revision_id": third["id"]}
    )
    assert retry.status_code == 200
    assert retry.json() == {"revision": fourth, "created": False}
    # A different change from a stale base is a conflict.
    stale = api.post(
        f"{url}/evidence",
        json={"base_revision_id": third["id"], "item": item | {"id": "E-LATE"}},
    )
    assert stale.status_code == 409


def test_evidence_referenced_by_a_dispute_cannot_be_removed():
    dossier = Dossier.model_validate(dossier_json("contradictory-witnesses"))
    referenced = dossier.disputed_claims[0].supporting[0]
    with pytest.raises(RevisionRejected):
        remove_evidence(dossier, referenced)


def test_cross_case_identifiers_are_rejected(api):
    first = new_case(api)
    second = new_case(api, title="Other matter")
    response = api.get(
        f"{API}/cases/{second['id']}/revisions/{first['current_revision_id']}"
    )
    assert response.status_code == 404
    evidence = api.get(
        f"{API}/cases/{second['id']}/revisions/{first['current_revision_id']}/evidence"
    )
    assert evidence.status_code == 404
    assert api.get(f"{API}/cases/{first['id']}/revisions/not-a-uuid").status_code == 422


def test_deletion_rules():
    with client(workflow_worker_enabled=False) as api:
        case = new_case(api)
        assert api.delete(f"{API}/cases/{case['id']}").status_code == 403
    with client(workflow_worker_enabled=False, cases_allow_deletion=True) as api:
        case = new_case(api)
        url = f"{API}/cases/{case['id']}"
        assert api.delete(url).json()["code"] == "not_archived"
        real = api.post(
            f"{API}/cases", json={"title": "Real", "classification": "real"}
        ).json()
        api.post(f"{API}/cases/{real['id']}/archive")
        assert api.delete(f"{API}/cases/{real['id']}").json()["code"] == "not_eligible"
        api.post(f"{url}/archive")
        deleted = api.delete(url)
        assert deleted.status_code == 200
        assert deleted.json()["deleted_revisions"] == 1
        assert api.get(url).status_code == 404


def test_request_body_limit(api):
    huge = {"title": "x" * 40_000}
    with client(workflow_worker_enabled=False, max_request_bytes=16_384) as small:
        response = small.post(f"{API}/cases", json=huge)
        assert response.status_code == 413
        assert response.json()["code"] == "too_large"


def test_case_endpoints_are_local_only():
    with client(workflow_worker_enabled=False, environment="development") as api:
        remote = TestClient(
            api.app_ref, client=("203.0.113.9", 4000), base_url="http://localhost"
        )
        assert remote.get(f"{API}/cases").status_code == 403
        loopback = TestClient(
            api.app_ref, client=("127.0.0.1", 4000), base_url="http://localhost"
        )
        assert loopback.get(f"{API}/cases").status_code == 200
        assert remote.get(f"{API}/health").status_code == 200
    token = "t" * 32
    with client(
        workflow_worker_enabled=False, environment="development", execution_token=token
    ) as api:
        remote = TestClient(
            api.app_ref, client=("203.0.113.9", 4000), base_url="http://localhost"
        )
        assert remote.get(f"{API}/cases").status_code == 401
        allowed = remote.get(f"{API}/cases", headers={"X-Judge-Execution-Token": token})
        assert allowed.status_code == 200


def test_prepare_revision_is_deterministic():
    dossier = Dossier.model_validate(dossier_json())
    request = RevisionCreate(dossier=dossier)
    first = prepare_revision(
        classification="fictional",
        research_use="public-research",
        request=request,
        parent=None,
        source="import",
    )
    second = prepare_revision(
        classification="fictional",
        research_use="public-research",
        request=request,
        parent=None,
        source="import",
    )
    assert first.fingerprint == second.fingerprint
    assert first.digest == second.digest
    assert [r["content_sha256"] for r in first.evidence_rows] == [
        evidence_hash(item) for item in dossier.evidence
    ]
