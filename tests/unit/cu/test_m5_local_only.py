"""M5 local-only hard-block regressions (offline, no GUI, no billable calls)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

import dodaios.cu.engine as engine_mod
from dodaios.core.protocols import BrainDelta, HarnessTask, ImageBlock
from dodaios.cu.brain_call import BrainReply, CUNoVisionProviderError, call_vision_brain
from dodaios.cu.capture import Frame, VisualProbe
from dodaios.cu.geometry import CoordinateMapper, MonitorInfo
from dodaios.harness.computer_use_planner import (
    ComputerUsePlannerSelector,
    iter_last_resort_vision,
)


class _FakeBrain:
    supports_tools = False

    def __init__(
        self,
        *,
        text: str = '{"action": "wait", "ms": 1}',
        supports_vision: bool = True,
    ) -> None:
        self.text = text
        self.supports_vision = supports_vision
        self.calls = 0

    async def complete(self, req: Any):  # type: ignore[no-untyped-def]
        self.calls += 1
        if self.text:
            yield BrainDelta(content=self.text)
        yield BrainDelta(finish_reason="stop")

    def estimate_cost(self, req: Any) -> float:
        return 0.0


class _FakeManager:
    active_provider = "codex"

    def __init__(self, brains: dict[str, _FakeBrain], cu_provider: str = "") -> None:
        self.brains = brains
        self._cu_provider_value = cu_provider
        self.requested: list[tuple[str, str | None]] = []

    def _build_fallback_chain(self, level: str) -> list[tuple[str, str | None]]:
        assert level == "fast"
        return [("codex", None), ("openai", None), ("ollama", None)]

    def _get_brain(self, name: str, model: str | None = None) -> _FakeBrain:
        self.requested.append((name, model))
        return self.brains[name]

    def _cu_model(self, name: str) -> str | None:
        return None

    def _cu_provider(self) -> str:
        return self._cu_provider_value

    def _fast_model(self, provider: str) -> str | None:
        return None


def _prompt(provider: str, brain: Any) -> tuple[str, str]:
    return "system", "user"


def _image() -> list[ImageBlock]:
    return [ImageBlock(mime="image/jpeg", data_b64="QQ==", source_hash="x")]


@pytest.mark.asyncio
async def test_local_only_never_attempts_nonlocal_and_serves_local() -> None:
    manager = _FakeManager(
        {
            "codex": _FakeBrain(),
            "openai": _FakeBrain(),
            "ollama": _FakeBrain(text='{"action": "done"}'),
        }
    )
    reply = await call_vision_brain(
        manager, build_prompt=_prompt, images=_image(), local_only=True,
    )
    assert reply.provider == "ollama"
    assert ("codex", None) not in manager.requested
    assert ("openai", None) not in manager.requested
    assert manager.brains["codex"].calls == 0
    assert manager.brains["openai"].calls == 0
    assert manager.brains["ollama"].calls == 1


@pytest.mark.asyncio
async def test_local_only_blocks_nonlocal_cu_provider_hoist() -> None:
    manager = _FakeManager(
        {
            "codex": _FakeBrain(),
            "openai": _FakeBrain(),
            "ollama": _FakeBrain(text='{"action": "done"}'),
        },
        cu_provider="codex",
    )
    reply = await call_vision_brain(
        manager, build_prompt=_prompt, images=_image(), local_only=True,
    )
    assert reply.provider == "ollama"
    assert ("codex", None) not in manager.requested


@pytest.mark.asyncio
async def test_local_only_fails_closed_without_local_brain() -> None:
    manager = _FakeManager(
        {
            "codex": _FakeBrain(),
            "openai": _FakeBrain(),
        }
    )
    manager._build_fallback_chain = lambda level: [("codex", None), ("openai", None)]  # type: ignore[method-assign]
    manager._registry = SimpleNamespace(available=lambda: ["codex", "openai"])  # type: ignore[attr-defined]
    with pytest.raises(CUNoVisionProviderError, match="local-only"):
        await call_vision_brain(
            manager, build_prompt=_prompt, images=_image(), local_only=True,
        )
    assert manager.requested == []


@pytest.mark.asyncio
async def test_normal_mission_chain_unchanged() -> None:
    manager = _FakeManager(
        {
            "codex": _FakeBrain(text='{"action": "done"}'),
            "openai": _FakeBrain(),
            "ollama": _FakeBrain(),
        }
    )
    reply = await call_vision_brain(
        manager, build_prompt=_prompt, images=_image(), local_only=False,
    )
    assert reply.provider == "codex"
    assert manager.requested[0] == ("codex", None)


def test_selector_local_only_skips_nonlocal_before_get_brain() -> None:
    manager = _FakeManager(
        {
            "codex": _FakeBrain(),
            "ollama": _FakeBrain(),
        }
    )
    selector = ComputerUsePlannerSelector(
        manager=manager,
        chain=[("codex", None), ("ollama", None)],
        local_only=True,
    )
    yielded = list(selector.iter_candidates(images_attached=True))
    assert [p for _, p, _, _ in yielded] == ["ollama"]
    assert manager.requested == [("ollama", None)]
    assert selector.nonlocal_blocked == 1
    assert any(e.kind == "nonlocal_blocked" for e in selector.errors)


def test_iter_last_resort_vision_local_only_skips_nonlocal() -> None:
    manager = _FakeManager(
        {
            "codex": _FakeBrain(),
            "ollama": _FakeBrain(),
        }
    )
    manager._registry = SimpleNamespace(available=lambda: ["codex", "ollama"])  # type: ignore[attr-defined]
    yielded = list(
        iter_last_resort_vision(manager, already_tried=set(), local_only=True),
    )
    assert [p for p, _, _ in yielded] == ["ollama"]
    assert manager.requested == [("ollama", None)]


def test_is_local_only_mission_flag_matrix() -> None:
    env_1 = SimpleNamespace(env={"JARVIS_CU_LOCAL_ONLY": "1"})
    env_true = SimpleNamespace(env={"JARVIS_CU_LOCAL_ONLY": "true"})
    env_0 = SimpleNamespace(env={"JARVIS_CU_LOCAL_ONLY": "0"})
    empty = SimpleNamespace(env={})
    assert engine_mod._is_local_only_mission(env_1, SimpleNamespace()) is True
    assert engine_mod._is_local_only_mission(env_true, SimpleNamespace()) is True
    assert engine_mod._is_local_only_mission(empty, SimpleNamespace(local_only=True)) is True
    assert engine_mod._is_local_only_mission(empty, SimpleNamespace()) is False
    assert engine_mod._is_local_only_mission(env_0, SimpleNamespace()) is False


@pytest.mark.asyncio
async def test_run_cu_loop_propagates_local_only_to_decide_judge_and_refine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monitor = MonitorInfo(left=0, top=0, width=800, height=600, is_primary=True)
    frame = Frame(
        jpeg=b"\xff\xd8\xff",
        sha256="f1",
        thumb=b"same",
        image_width=800,
        image_height=600,
        mapper=CoordinateMapper(0, 0, 800, 600, 800, 600),
        captured_at_ns=0,
        stable=True,
    )
    local_only_flags: list[tuple[str, bool]] = []
    call_count = 0

    async def _fake_call_vision(manager: Any, **kwargs: Any) -> BrainReply:
        nonlocal call_count
        call_count += 1
        local_only = bool(kwargs.get("local_only", False))
        max_tokens = kwargs.get("max_tokens")
        if max_tokens == engine_mod._DECIDE_MAX_TOKENS:
            local_only_flags.append(("decide", local_only))
            if call_count == 1:
                return BrainReply(
                    text='{"action": "click", "x": 100, "y": 100, "target": "Go"}',
                    provider="ollama",
                    model="local",
                )
            return BrainReply(
                text='{"action": "done", "reason": "ok"}',
                provider="ollama",
                model="local",
            )
        if max_tokens == 64:
            local_only_flags.append(("refine", local_only))
            return BrainReply(text='{"found": false}', provider="ollama", model="local")
        local_only_flags.append(("judge", local_only))
        return BrainReply(
            text='{"done": true, "proof": "verified"}',
            provider="ollama",
            model="local",
        )

    async def _fake_snapshot(**_kw: Any) -> tuple[list[str], str, str | None, list[Any]]:
        return ([], "", None, [])

    async def _fake_dispatch(
        _ctx: Any, _tool_name: str, _args: dict[str, Any], _trace: Any,
    ) -> tuple[bool, str]:
        return (True, "ok")

    async def _fake_effect(*_a: Any, **_kw: Any) -> tuple[None, bool, bool, bool]:
        return (None, True, False, False)

    async def _fake_focus(*_a: Any, **_kw: Any) -> bool:
        return False

    probe = VisualProbe(global_thumb=b"f", local=((10, 10), b"c"))
    sig = ("handle", 77, (0, 0, 800, 600))
    target = SimpleNamespace(
        window=SimpleNamespace(handle=77),
        rect=(0, 0, 800, 600),
        signature=sig,
    )

    monkeypatch.setattr(engine_mod, "_wayland_refusal", lambda: None)
    monkeypatch.setattr(engine_mod, "list_monitors", lambda: [monitor])
    monkeypatch.setattr(engine_mod, "select_capture_target", lambda *_a, **_kw: monitor)
    monkeypatch.setattr(engine_mod, "read_foreground_target", lambda: target)
    monkeypatch.setattr(engine_mod, "foreground_matches_or_same_app", lambda *_a, **_kw: True)
    monkeypatch.setattr(engine_mod, "capture_stable_frame", lambda *_a, **_kw: frame)
    monkeypatch.setattr(engine_mod, "foreground_ui_snapshot", _fake_snapshot)
    monkeypatch.setattr(engine_mod, "_foreground_title", lambda: "App")
    monkeypatch.setattr(engine_mod, "_live_window_state_signature", lambda: _async_val(sig))
    monkeypatch.setattr(engine_mod, "grab_visual_probe", lambda *_a, **_kw: probe)
    monkeypatch.setattr(engine_mod, "grab_region", lambda *_a, **_kw: None)
    monkeypatch.setattr(engine_mod, "_wait_for_visual_effect", _fake_effect)
    monkeypatch.setattr(engine_mod, "verify_click_focus_point", _fake_focus)
    monkeypatch.setattr(engine_mod, "_dispatch_tool", _fake_dispatch)
    monkeypatch.setattr(engine_mod, "call_vision_brain", _fake_call_vision)

    # Return a tiny valid RGB buffer for grab_region so _zoom_refine_point calls call_vision_brain.
    monkeypatch.setattr(
        engine_mod,
        "grab_region",
        lambda *_a, **_kw: ((10, 10), b"\x00" * (10 * 10 * 3)),
    )

    task = HarnessTask(prompt="Click Go and finish", env={"JARVIS_CU_LOCAL_ONLY": "1"})
    ctx = SimpleNamespace(
        brain_manager=object(),
        tool_executor=object(),
        bus=None,
        step_budget=5,
        settle_scale=0.0,
    )
    results = [r async for r in engine_mod.run_cu_loop(task, ctx)]
    assert any("local-only: nonlocal providers hard-blocked" in (r.stdout or "") for r in results)
    assert results[-1].exit_code == 0
    assert ("decide", True) in local_only_flags
    assert ("refine", True) in local_only_flags
    assert ("judge", True) in local_only_flags


async def _async_val(val: Any) -> Any:
    return val
