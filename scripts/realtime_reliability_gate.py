"""Release gate for realtime reliability and measured latency.

Two deliberately separate checks live here:

* ``--contract-soak`` checks exactly-once audio and turn completion on the
  current native session using in-memory providers with no live credentials.
* ``--report`` validates the schema and numerical thresholds of a report
  labelled as an instrumented local-inference target. Contract-mode output is
  schema-separated; authenticity still requires workflow-owned collection.

Physical microphone/acoustic-echo checks and macOS TCC permission prompts are
manual release sign-offs.  Neither mode claims to automate them.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

SCHEMA_VERSION = 2
MIN_WARM_CONNECTS = 100
MIN_TURNS = 500
MIN_BARGE_SAMPLES = 20
MIN_FAILBACK_SAMPLES = 20
MIN_REGRESSION_SAMPLES = 50

TTFA_P50_LIMIT_MS = 800.0
TTFA_P95_LIMIT_MS = 1_200.0
BARGE_STOP_P95_LIMIT_MS = 250.0
FAILBACK_MAX_LIMIT_MS = 2_000.0
UNAFFECTED_REGRESSION_MAX_MS = 50.0

CANONICAL_TTFA_FIELD = "first_final_to_first_audio_ms"
CANONICAL_COLLECTOR = "jarvis-realtime-target-collector"
CANONICAL_COLLECTOR_VERSION = 1
CANONICAL_EVENT_SOURCE = "RealtimeSessionPostmortem.first_final_to_first_audio_ms"
CANONICAL_CLOCK = "time.perf_counter_ns"
_FULL_SHA_RE = re.compile(r"[0-9a-f]{40}")
_REPORT_PLATFORMS = frozenset({"windows", "macos", "linux"})
_REPORT_ARCHITECTURES = frozenset({"x86_64", "arm64"})

REQUIRED_SCENARIOS = frozenset(
    {
        "three_turns_de",
        "barge_in_followup",
        "delegation",
        "detached_delegate_delivery",
        "provider_replacement",
    }
)


@dataclass(frozen=True, slots=True)
class GateResult:
    """One content-free release-gate verdict."""

    failures: tuple[str, ...]
    warm_connects: int = 0
    turns: int = 0
    ttfa_p50_ms: float = 0.0
    ttfa_p95_ms: float = 0.0
    barge_stop_p95_ms: float = 0.0
    failback_max_ms: float = 0.0
    unaffected_regression_max_ms: float = 0.0

    @property
    def passed(self) -> bool:
        return not self.failures


def _percentile(values: Sequence[float], percentile: float) -> float:
    """Return a linearly interpolated percentile over finite measurements."""
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return 0.0
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * percentile / 100.0
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def _measurements(
    report: Mapping[str, Any],
    key: str,
    failures: list[str],
    *,
    minimum: int,
    allow_negative: bool = False,
) -> list[float]:
    raw = report.get(key)
    if not isinstance(raw, list):
        failures.append(f"{key} must be a JSON array")
        return []
    values: list[float] = []
    for index, value in enumerate(raw):
        if isinstance(value, bool):
            failures.append(f"{key}[{index}] is not a numeric measurement")
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            failures.append(f"{key}[{index}] is not a numeric measurement")
            continue
        if not math.isfinite(number):
            failures.append(f"{key}[{index}] must be finite")
            continue
        if not allow_negative and number < 0.0:
            failures.append(f"{key}[{index}] must be non-negative")
            continue
        values.append(number)
    if len(values) < minimum:
        failures.append(f"{key} has {len(values)} samples; need at least {minimum}")
    return values


def report_evidence_sha256(report: Mapping[str, Any]) -> str:
    """Detect mismatches between provenance and canonical report fields.

    The collector writes this digest after capturing raw production
    ``RealtimeSessionPostmortem`` values. This unkeyed digest is an integrity
    check, not proof that measurements came from a real target; authenticity
    requires workflow-owned same-SHA collection plus manual acoustic sign-off.
    """
    payload = {
        "schema_version": report.get("schema_version"),
        "commit_sha": report.get("commit_sha"),
        "target": report.get("target"),
        "capabilities": report.get("capabilities"),
        CANONICAL_TTFA_FIELD: report.get(CANONICAL_TTFA_FIELD),
        "barge_stop_ms": report.get("barge_stop_ms"),
        "failback_ms": report.get("failback_ms"),
        "unaffected_turn_regression_ms": report.get(
            "unaffected_turn_regression_ms"
        ),
        "turns_completed": report.get("turns_completed"),
        "orphan_deliveries": report.get("orphan_deliveries"),
        "duplicate_deliveries": report.get("duplicate_deliveries"),
        "scenario_results": report.get("scenario_results"),
    }
    try:
        canonical = json.dumps(
            payload,
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    except (TypeError, ValueError):
        return ""
    return hashlib.sha256(canonical).hexdigest()


def _utc_timestamp(value: Any, key: str, failures: list[str]) -> datetime | None:
    raw = str(value or "").strip()
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        failures.append(f"provenance.{key} must be an ISO-8601 UTC timestamp")
        return None
    if parsed.tzinfo is None or parsed.utcoffset() != UTC.utcoffset(parsed):
        failures.append(f"provenance.{key} must include the UTC offset")
        return None
    return parsed


def _validate_provenance(report: Mapping[str, Any], failures: list[str]) -> None:
    provenance = report.get("provenance")
    if not isinstance(provenance, Mapping):
        failures.append("provenance must be a JSON object from the target collector")
        return
    expected = {
        "collector": CANONICAL_COLLECTOR,
        "collector_version": CANONICAL_COLLECTOR_VERSION,
        "event_source": CANONICAL_EVENT_SOURCE,
        "clock": CANONICAL_CLOCK,
    }
    for key, value in expected.items():
        if provenance.get(key) != value:
            failures.append(f"provenance.{key} must be {value!r}")
    try:
        UUID(str(provenance.get("measurement_id", "")))
    except (ValueError, AttributeError):
        failures.append("provenance.measurement_id must be a UUID")
    started = _utc_timestamp(provenance.get("started_at"), "started_at", failures)
    completed = _utc_timestamp(provenance.get("completed_at"), "completed_at", failures)
    if started is not None and completed is not None:
        if completed <= started:
            failures.append("provenance.completed_at must be after started_at")
        elif (completed - started).total_seconds() > 86_400:
            failures.append("provenance measurement window must not exceed 24 hours")
    evidence = str(provenance.get("evidence_sha256", "") or "").strip().lower()
    expected_evidence = report_evidence_sha256(report)
    if not expected_evidence or evidence != expected_evidence:
        failures.append("provenance.evidence_sha256 does not match the report evidence")


def evaluate_report(
    report: Mapping[str, Any],
    *,
    expected_sha: str,
    expected_platform: str,
    expected_architecture: str,
) -> GateResult:
    """Validate one candidate target report against the numerical SLOs."""
    failures: list[str] = []
    if report.get("schema_version") != SCHEMA_VERSION:
        failures.append(
            f"schema_version must be {SCHEMA_VERSION}, got {report.get('schema_version')!r}"
        )
    if report.get("measurement_mode") != "instrumented_target":
        failures.append(
            "measurement_mode must be 'instrumented_target'; synthetic or "
            "contract-only measurements cannot release the realtime path"
        )

    capabilities = report.get("capabilities")
    if not isinstance(capabilities, Mapping) or capabilities.get("local_inference") is not True:
        failures.append("capabilities.local_inference must be true")

    expected_sha = str(expected_sha or "").strip().lower()
    commit_sha = str(report.get("commit_sha", "") or "").strip().lower()
    if _FULL_SHA_RE.fullmatch(expected_sha) is None:
        failures.append("expected_sha must be a full 40-character Git commit SHA")
    if commit_sha != expected_sha:
        failures.append(
            f"commit_sha {commit_sha!r} does not match expected release SHA {expected_sha!r}"
        )

    expected_platform = str(expected_platform or "").strip().lower()
    expected_architecture = str(expected_architecture or "").strip().lower()
    if expected_platform not in _REPORT_PLATFORMS:
        failures.append(f"unsupported expected platform {expected_platform!r}")
    if expected_architecture not in _REPORT_ARCHITECTURES:
        failures.append(f"unsupported expected architecture {expected_architecture!r}")
    target = report.get("target")
    if not isinstance(target, Mapping):
        failures.append("target must identify the measured platform and architecture")
    else:
        if target.get("platform") != expected_platform:
            failures.append(
                f"target.platform must be {expected_platform!r}, got "
                f"{target.get('platform')!r}"
            )
        if target.get("architecture") != expected_architecture:
            failures.append(
                f"target.architecture must be {expected_architecture!r}, got "
                f"{target.get('architecture')!r}"
            )

    _validate_provenance(report, failures)

    ttfa = _measurements(
        report,
        CANONICAL_TTFA_FIELD,
        failures,
        minimum=MIN_WARM_CONNECTS,
    )
    barge = _measurements(
        report,
        "barge_stop_ms",
        failures,
        minimum=MIN_BARGE_SAMPLES,
    )
    failback = _measurements(
        report,
        "failback_ms",
        failures,
        minimum=MIN_FAILBACK_SAMPLES,
    )
    regression = _measurements(
        report,
        "unaffected_turn_regression_ms",
        failures,
        minimum=MIN_REGRESSION_SAMPLES,
        allow_negative=True,
    )

    raw_turns = report.get("turns_completed", 0)
    if isinstance(raw_turns, bool) or not isinstance(raw_turns, int):
        turns = 0
        failures.append("turns_completed must be an integer")
    else:
        turns = raw_turns
    if turns < MIN_TURNS:
        failures.append(f"turns_completed is {turns}; need at least {MIN_TURNS}")

    for key in ("orphan_deliveries", "duplicate_deliveries"):
        raw_value = report.get(key, -1)
        value = raw_value if isinstance(raw_value, int) and not isinstance(raw_value, bool) else -1
        if value != 0:
            failures.append(f"{key} must be exactly 0, got {report.get(key)!r}")

    scenarios = report.get("scenario_results")
    if not isinstance(scenarios, Mapping):
        failures.append("scenario_results must map scenario names to booleans")
    else:
        missing = sorted(REQUIRED_SCENARIOS - set(scenarios))
        if missing:
            failures.append(f"scenario_results missing: {', '.join(missing)}")
        failed = sorted(name for name in REQUIRED_SCENARIOS if scenarios.get(name) is not True)
        if failed:
            failures.append(f"scenario_results failed: {', '.join(failed)}")

    ttfa_p50 = _percentile(ttfa, 50.0)
    ttfa_p95 = _percentile(ttfa, 95.0)
    barge_p95 = _percentile(barge, 95.0)
    failback_max = max(failback, default=0.0)
    regression_max = max(regression, default=0.0)

    if ttfa and ttfa_p50 > TTFA_P50_LIMIT_MS:
        failures.append(f"warm TTFA p50 {ttfa_p50:.1f}ms exceeds {TTFA_P50_LIMIT_MS:.0f}ms")
    if ttfa and ttfa_p95 > TTFA_P95_LIMIT_MS:
        failures.append(f"warm TTFA p95 {ttfa_p95:.1f}ms exceeds {TTFA_P95_LIMIT_MS:.0f}ms")
    if barge and barge_p95 > BARGE_STOP_P95_LIMIT_MS:
        failures.append(f"barge stop p95 {barge_p95:.1f}ms exceeds {BARGE_STOP_P95_LIMIT_MS:.0f}ms")
    if failback and failback_max > FAILBACK_MAX_LIMIT_MS:
        failures.append(f"failback max {failback_max:.1f}ms exceeds {FAILBACK_MAX_LIMIT_MS:.0f}ms")
    if regression and regression_max > UNAFFECTED_REGRESSION_MAX_MS:
        failures.append(
            f"unaffected-turn regression max {regression_max:.1f}ms exceeds "
            f"{UNAFFECTED_REGRESSION_MAX_MS:.0f}ms"
        )

    return GateResult(
        failures=tuple(failures),
        warm_connects=len(ttfa),
        turns=turns,
        ttfa_p50_ms=ttfa_p50,
        ttfa_p95_ms=ttfa_p95,
        barge_stop_p95_ms=barge_p95,
        failback_max_ms=failback_max,
        unaffected_regression_max_ms=regression_max,
    )


async def run_contract_soak() -> dict[str, int]:
    """Exercise the current session event path with two in-memory provider types."""
    from tempfile import TemporaryDirectory

    from dodaios.live.native import NativeLiveVoiceSession
    from dodaios.live.state import LiveLedger
    from dodaios.live.tools import LiveTools
    from dodaios.realtime.protocol import RealtimeEvent
    from tests.fakes.fake_native_voice import (
        FakeToolGateway,
        gemini_like_provider,
        local_voice_like_provider,
    )

    config = SimpleNamespace(
        brain=SimpleNamespace(reply_language="auto", providers={}, realtime=None),
        voice=SimpleNamespace(realtime_tool_declaration_budget_tokens=0),
    )
    providers = (gemini_like_provider, local_voice_like_provider)
    connects = turns = 0
    with TemporaryDirectory(prefix="live-contract-") as folder:
        ledger = LiveLedger(Path(folder) / "contract.sqlite3")
        try:
            for index in range(MIN_WARM_CONNECTS):
                provider = providers[index % len(providers)]()
                key = f"contract-{index}"
                frames: list[dict[str, Any]] = []
                audio: list[bytes] = []

                async def send_json(frame: dict[str, Any]) -> None:
                    frames.append(frame)

                async def send_binary(chunk: bytes) -> None:
                    audio.append(chunk)

                session = NativeLiveVoiceSession(
                    session_id=key, config=config, providers=[provider],
                    send_json=send_json, send_binary=send_binary,
                )
                wire = await provider.open_session(SimpleNamespace(model="contract"))
                session._connection = wire
                session._ledger = ledger
                session._tools = LiveTools(
                    FakeToolGateway(), ledger, key, language="en", backend_model=""
                )
                try:
                    for turn in range(index, MIN_TURNS, MIN_WARM_CONNECTS):
                        frames.clear()
                        audio.clear()
                        pcm = turn.to_bytes(2, "little") * 240
                        chunk = SimpleNamespace(pcm=pcm, sample_rate=24_000)
                        await session._native_event(RealtimeEvent(type="audio_delta", audio=chunk))
                        await session._native_event(RealtimeEvent(type="turn_complete"))
                        completed = sum(f.get("type") == "turn_complete" for f in frames)
                        if audio != [pcm] or completed != 1:
                            raise AssertionError(f"Incorrect audio or completion count on turn {turn}")
                        turns += 1
                finally:
                    await wire.close()
                if not wire.closed:
                    raise AssertionError(f"Connection {index} did not close")
                connects += 1
        finally:
            ledger.close()
    if connects != MIN_WARM_CONNECTS or turns != MIN_TURNS:
        raise AssertionError("Incomplete contract soak")
    return {"warm_connects": connects, "turns": turns}


def _print_result(result: GateResult) -> None:
    if result.passed:
        print(
            "PASS: candidate target report met every numerical SLO threshold "
            f"({result.warm_connects} warm connects, {result.turns} turns; "
            f"TTFA p50={result.ttfa_p50_ms:.1f}ms "
            f"p95={result.ttfa_p95_ms:.1f}ms; "
            f"barge p95={result.barge_stop_p95_ms:.1f}ms; "
            f"failback max={result.failback_max_ms:.1f}ms)."
        )
        print(
            "TTFA ends at Jarvis's PCM output callback, not confirmed device "
            "playback; release still requires same-SHA collection and manual "
            "acoustic sign-off."
        )
    else:
        print("FAIL: realtime release gate did not pass:")
        for failure in result.failures:
            print(f"  - {failure}")
    print(
        "MANUAL SIGN-OFF STILL REQUIRED: physical microphone/acoustic echo, "
        "real speaker stop, device hot-plug, and macOS TCC permission flow."
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--report",
        type=Path,
        help="instrumented target JSON report to validate",
    )
    mode.add_argument(
        "--contract-soak",
        action="store_true",
        help="run the key-free 100-connect/500-turn provider contract soak",
    )
    parser.add_argument(
        "--expected-sha",
        help="exact 40-character release commit SHA required by --report",
    )
    parser.add_argument(
        "--expected-platform",
        choices=sorted(_REPORT_PLATFORMS),
        help="canonical measured target platform required by --report",
    )
    parser.add_argument(
        "--expected-architecture",
        choices=sorted(_REPORT_ARCHITECTURES),
        help="canonical measured target architecture required by --report",
    )
    args = parser.parse_args(argv)

    if args.contract_soak:
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
            metrics = asyncio.run(run_contract_soak())
        except (AssertionError, TimeoutError, RuntimeError, ValueError) as exc:
            print(f"FAIL: provider-neutral contract soak: {exc}")
            return 1
        print(
            "PASS: native audio contract "
            f"({metrics['warm_connects']} synthetic connections, {metrics['turns']} turns)."
        )
        print(
            "This is orchestration proof only; run --report with measured "
            "local-inference data before release."
        )
        print(
            "MANUAL SIGN-OFF STILL REQUIRED: physical microphone/acoustic echo, "
            "real speaker stop, device hot-plug, and macOS TCC permission flow."
        )
        return 0

    if not (
        args.expected_sha
        and args.expected_platform
        and args.expected_architecture
    ):
        print(
            "FAIL: --report requires --expected-sha, --expected-platform, "
            "and --expected-architecture"
        )
        return 2
    try:
        raw = json.loads(args.report.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"FAIL: cannot read reliability report: {exc}")
        return 1
    if not isinstance(raw, Mapping):
        print("FAIL: reliability report root must be a JSON object")
        return 1
    result = evaluate_report(
        raw,
        expected_sha=args.expected_sha,
        expected_platform=args.expected_platform,
        expected_architecture=args.expected_architecture,
    )
    _print_result(result)
    return 0 if result.passed else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    raise SystemExit(main())
