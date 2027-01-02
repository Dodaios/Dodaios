"""M5 navigation oracle regressions (offline, no GUI, no billable calls).

Covers the OPR-20261114-01 failure: the goal asks to open example.com,
click "Learn more" and finish on the destination page.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

import dodaios.cu.engine as engine_mod
from dodaios.cu.brain_call import BrainReply
from dodaios.cu.capture import Frame
from dodaios.cu.geometry import CoordinateMapper, MonitorInfo
from dodaios.cu.navigation_oracle import (
    destination_evidence,
    has_weak_destination_cues,
    history_shows_link_click,
    is_m5_navigation_goal,
    navigation_oracle_verdict,
)

M5_GOAL = (
    "Open Chrome and navigate to example.com. Then click the 'Learn more' "
    "link on the Example Domain page. Finish once the destination page is shown."
)

M5_HISTORY_OK = [
    "step 1: click_element('New tab') -> OK",
    "step 2: type('example.com') -> OK",
    "step 5: click_element('Learn more') -> OK (role=Hyperlink rect=(950,700,120,24))",
]

M5_DEST_LABELS = ["Example Domains", "IANA", "Help", "Learn more about Example Domains"]
M5_DEST_TITLE = "Example Domains - IANA"
M5_DEST_FIELD = '"Address and search bar" currently contains "https://iana.org/help/example-domains"'


def _dummy_frame() -> Frame:
    return Frame(
        jpeg=b"\xff\xd8\xff",
        sha256="abc",
        thumb=b"t",
        image_width=100,
        image_height=100,
        mapper=CoordinateMapper(0, 0, 100, 100, 100, 100),
        captured_at_ns=0,
        stable=True,
    )


def _dummy_monitor() -> MonitorInfo:
    return MonitorInfo(left=0, top=0, width=100, height=100, is_primary=True)


def test_m5_goal_detected() -> None:
    assert is_m5_navigation_goal(M5_GOAL) is True


def test_non_navigation_goal_not_applicable() -> None:
    assert is_m5_navigation_goal("Open notepad and type hello") is False
    applicable, done, _ = navigation_oracle_verdict(
        "Open notepad and type hello", M5_HISTORY_OK, M5_DEST_LABELS, M5_DEST_TITLE,
    )
    assert (applicable, done) == (False, False)


def test_m5_full_chain_confirms_destination() -> None:
    applicable, done, proof = navigation_oracle_verdict(
        M5_GOAL, M5_HISTORY_OK, M5_DEST_LABELS, M5_DEST_TITLE, M5_DEST_FIELD,
    )
    assert applicable is True
    assert done is True
    assert "iana.org/help/example-domains" in proof
    assert "Learn more" in proof


def test_m5_premature_finish_still_on_source_rejected() -> None:
    applicable, done, reason = navigation_oracle_verdict(
        M5_GOAL, [], ["Example Domain", "Learn more"], "Example Domain",
    )
    assert applicable is True
    assert done is False
    assert "still on the" in reason


def test_m5_wrong_destination_rejected() -> None:
    applicable, done, _ = navigation_oracle_verdict(
        M5_GOAL, M5_HISTORY_OK, ["Some other site", "Welcome"], "Some other site",
    )
    assert applicable is True
    assert done is False


def test_m5_link_never_clicked_rejected_even_on_destination_cues() -> None:
    applicable, done, reason = navigation_oracle_verdict(
        M5_GOAL, [], M5_DEST_LABELS, M5_DEST_TITLE, M5_DEST_FIELD,
    )
    assert applicable is True
    assert done is False
    assert "no observed click" in reason


def test_m5_spoofed_single_cue_rejected() -> None:
    assert destination_evidence(["iana", "random"], "random page", "") == ""
    assert destination_evidence(["Example Domains"], "random page", "") == ""


def test_m5_title_spoof_without_url_rejected() -> None:
    labels = ["Example Domains", "IANA", "Help"]
    title = "Example Domains - IANA"
    assert destination_evidence(labels, title, "") == ""
    assert has_weak_destination_cues(labels, title, "") is True
    applicable, done, reason = navigation_oracle_verdict(
        M5_GOAL, M5_HISTORY_OK, labels, title, "",
    )
    assert applicable is True
    assert done is False
    assert "iana.org" in reason


def test_m5_strong_host_in_labels_confirms() -> None:
    labels = ["Example Domains", "IANA", "https://iana.org/help/example-domains"]
    applicable, done, _ = navigation_oracle_verdict(
        M5_GOAL, M5_HISTORY_OK, labels, M5_DEST_TITLE, "",
    )
    assert (applicable, done) == (True, True)


def test_history_matcher_requires_ok() -> None:
    assert history_shows_link_click(M5_HISTORY_OK) is True
    assert history_shows_link_click(["step 5: click_element('Learn more') -> FAILED"]) is False
    assert history_shows_link_click(["step 5: click_element('Learn more') REFUSED"]) is False


@pytest.mark.asyncio
async def test_judge_done_repairs_m5_false_reject(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_call(*_a: Any, **_kw: Any) -> BrainReply:
        return BrainReply(
            text='{"done": false, "proof": "not example.com anymore"}',
            provider="fake",
            model=None,
        )

    monkeypatch.setattr(engine_mod, "call_vision_brain", _fake_call)
    done, proof = await engine_mod._judge_done(
        SimpleNamespace(brain_manager=object()),
        M5_GOAL,
        _dummy_monitor(),
        engine_mod._ImageCfg(max_dimension=1366, blob_dir=None),
        None,
        frame=_dummy_frame(),
        history=M5_HISTORY_OK,
        labels=M5_DEST_LABELS,
        window_title=M5_DEST_TITLE,
        field_hint=M5_DEST_FIELD,
    )
    assert done is True
    assert "iana.org/help/example-domains" in proof


@pytest.mark.asyncio
async def test_judge_done_overrides_premature_accept_on_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_call(*_a: Any, **_kw: Any) -> BrainReply:
        return BrainReply(
            text='{"done": true, "proof": "looks good"}',
            provider="fake",
            model=None,
        )

    monkeypatch.setattr(engine_mod, "call_vision_brain", _fake_call)
    done, proof = await engine_mod._judge_done(
        SimpleNamespace(brain_manager=object()),
        M5_GOAL,
        _dummy_monitor(),
        engine_mod._ImageCfg(max_dimension=1366, blob_dir=None),
        None,
        frame=_dummy_frame(),
        history=[],
        labels=["Example Domain", "Learn more"],
        window_title="Example Domain",
        field_hint="",
    )
    assert done is False
    assert "still on the" in proof


@pytest.mark.asyncio
async def test_judge_done_leaves_unrelated_goal_to_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_call(*_a: Any, **_kw: Any) -> BrainReply:
        return BrainReply(
            text='{"done": false, "proof": "notepad is empty"}',
            provider="fake",
            model=None,
        )

    monkeypatch.setattr(engine_mod, "call_vision_brain", _fake_call)
    done, proof = await engine_mod._judge_done(
        SimpleNamespace(brain_manager=object()),
        "Open notepad and type hello",
        _dummy_monitor(),
        engine_mod._ImageCfg(max_dimension=1366, blob_dir=None),
        None,
        frame=_dummy_frame(),
        history=M5_HISTORY_OK,
        labels=M5_DEST_LABELS,
        window_title=M5_DEST_TITLE,
        field_hint=M5_DEST_FIELD,
    )
    assert (done, proof) == (False, "notepad is empty")
