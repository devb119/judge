"""Verification challenge suite (Part P): injected defects and clean controls.

Offline: mock provider and the deterministic SampleCorpus. These are
engineering challenges for the deterministic checks, not a measurement of
substantive legal error detection.
"""

import pytest
from verification_challenges import CHALLENGES, run_suite


@pytest.fixture(scope="module")
def suite():
    return run_suite()


@pytest.mark.parametrize(
    "challenge", [c for c in CHALLENGES if c.expect == "detected"], ids=lambda c: c.id
)
def test_injected_defect_is_detected(suite, challenge):
    row = next(r for r in suite["challenges"] if r["id"] == challenge.id)
    assert row["detected"], row


def test_clean_controls_produce_no_invalid_findings(suite):
    assert suite["summary"]["false_positive_controls"] == 0
    assert all(c["status"] == "completed" for c in suite["controls"])


def test_misread_provision_is_left_for_human_review(suite):
    """A correctly cited provision with a wrong reading passes identity checks.
    Verification must not present that as substantive correctness."""
    row = next(r for r in suite["challenges"] if r["id"] == "misread-provision")
    assert row["detected"] is False
    assert row["status"] == "completed"


def test_ignored_contradiction_is_flagged_without_failing_the_run(suite):
    row = next(
        r for r in suite["challenges"] if r["id"] == "ignored-contradicting-evidence"
    )
    assert row["status"] == "completed" and not row["failed_closed"]
    assert any("does not acknowledge" in f for f in row["new_findings"])
