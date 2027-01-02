"""The release audit passes an advisory only under a dated exception that still holds."""

from __future__ import annotations

import datetime
import json
import subprocess

import pytest

from scripts.ci import audit_requirements as audit

TODAY = datetime.date(2026, 12, 29)
CVE = "CVE-2026-137940"
ACCEPTED = {CVE: datetime.date(2027, 1, 20)}


def _report(*, fixed: tuple[str, ...] = (), vuln: str = CVE, alias: str = "GHSA-x") -> dict:
    finding = {"id": vuln, "aliases": [alias], "fix_versions": list(fixed), "description": ""}
    return {
        "dependencies": [
            {"name": "httpx", "version": "0.28.1", "vulns": []},
            {"name": "pillow", "version": "13.0.0", "vulns": [finding]},
        ]
    }


def test_an_accepted_advisory_without_a_fix_passes() -> None:
    blocking, passed = audit.judge(_report(), ACCEPTED, TODAY)
    assert blocking == []
    assert passed == [f"pillow 13.0.0 {CVE}: no fixed release, accepted until 2027-01-20"]


def test_an_exception_also_matches_by_alias() -> None:
    blocking, passed = audit.judge(_report(vuln="PYSEC-1", alias=CVE), ACCEPTED, TODAY)
    assert (blocking, len(passed)) == ([], 1)


@pytest.mark.parametrize(
    ("report", "accepted", "today", "why"),
    [
        (_report(), {}, TODAY, "no exception"),
        (_report(vuln="CVE-2026-1"), ACCEPTED, TODAY, "no exception"),
        (_report(), ACCEPTED, datetime.date(2027, 1, 21), "its exception ended"),
        (_report(fixed=("13.1.0",)), ACCEPTED, TODAY, "fixed in 13.1.0"),
    ],
)
def test_every_other_finding_blocks(report, accepted, today, why) -> None:
    blocking, passed = audit.judge(report, accepted, today)
    assert passed == []
    assert len(blocking) == 1 and why in blocking[0]


def test_an_exception_for_unused_code_ends_when_the_product_uses_it(monkeypatch) -> None:
    monkeypatch.setitem(audit.MUST_STAY_UNUSED, CVE, "ImageMath")
    monkeypatch.setattr(audit, "users_of", lambda name: ["dodaios/vision/new.py"])
    blocking, _ = audit.judge(_report(), ACCEPTED, TODAY)
    assert "used in dodaios/vision/new.py" in blocking[0]


def test_the_product_does_not_use_the_code_an_exception_calls_unused() -> None:
    assert audit.users_of("Image"), "the search finds nothing at all"
    for name in {"ImageMath", *audit.MUST_STAY_UNUSED.values()}:
        assert audit.users_of(name) == []


def test_pillow_no_longer_has_an_exception_even_if_the_advisory_has_no_fix_metadata() -> None:
    accepted = audit.accepted_until()
    assert {CVE, "GHSA-rr9w-vmjp-9cg9"}.isdisjoint(accepted)
    blocking, passed = audit.judge(_report(alias="GHSA-rr9w-vmjp-9cg9"), accepted, TODAY)
    assert not passed
    assert len(blocking) == 1 and "no exception" in blocking[0]


def test_every_exception_in_the_repository_is_dated() -> None:
    accepted = audit.accepted_until()
    assert set(audit.MUST_STAY_UNUSED) <= set(accepted), "drop the name with its exception"
    assert all(type(until) is datetime.date for until in accepted.values())


@pytest.mark.parametrize(
    ("code", "stdout", "exit_code"),
    [
        (0, json.dumps({"dependencies": [{"name": "a", "version": "1", "vulns": []}]}), 0),
        (1, json.dumps(_report(fixed=("13.1.0",))), 1),
        # --strict: a lookup that failed is no clean audit.
        (1, json.dumps({"dependencies": [{"name": "a", "version": "1", "vulns": []}]}), 1),
        (1, "", 1),
        (0, json.dumps({"dependencies": []}), 1),
    ],
)
def test_only_a_complete_audit_can_pass(monkeypatch, code, stdout, exit_code) -> None:
    done = subprocess.CompletedProcess([], code, stdout=stdout, stderr="lookup failed")
    monkeypatch.setattr(audit.subprocess, "run", lambda *args, **kwargs: done)
    assert audit.main() == exit_code
