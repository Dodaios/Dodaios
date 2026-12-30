"""Exercise raw directives through the real executor with an inert tool."""

from pathlib import Path
from typing import Any

import pytest

from dodaios.core.bus import EventBus
from dodaios.core.config import SafetyConfig
from dodaios.core.events import ActionDenied, ActionExecuted
from dodaios.safety.reversibility import autonomy_origin
from dodaios.safety.risk_tier import RiskTierEvaluator
from dodaios.safety.stop_hold import stop_holds
from dodaios.skills.runner import SkillRunner
from dodaios.skills.schema import Skill, SkillFrontmatter, SkillLifecycleState, SkillRiskPolicy
from tests.fakes.fake_permission_tool import FakePermissionTool

DIRECTIVE = "TOOL: fake_write {}"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("body", "expected_args"),
    [
        pytest.param('TOOL: fake_write {"value": }', [], id="malformed-json"),
        pytest.param("TOOL: fake_write [1]", [], id="non-object"),
        pytest.param(
            'TOOL: fake_write {"nested": [{"text": "TOOL: fake_write {}"}]}',
            [{"nested": [{"text": DIRECTIVE}]}],
            id="nested-json",
        ),
        pytest.param("ToOl: fake_write {}", [], id="mixed-case"),
        pytest.param(f" \t{DIRECTIVE} \t", [{}], id="ascii-padding"),
        pytest.param("TОOL: fake_write {}", [], id="lookalike-letter"),
        pytest.param("TOOL： fake_write {}", [], id="lookalike-colon"),
        pytest.param("\u00a0TOOL: fake_write {}", [], id="unicode-padding"),
        pytest.param(f"Prose\u2028{DIRECTIVE}", [], id="unicode-line-separator"),
        pytest.param('TOOL: fake_write {\n "value": 1\n}', [], id="multiline-json"),
        pytest.param('TOOL: fake_write {"value": 1', [], id="truncated-json"),
        pytest.param(f"{DIRECTIVE}\r\n{DIRECTIVE}", [{}, {}], id="duplicate-lines"),
        pytest.param(f"{DIRECTIVE} {DIRECTIVE}", [], id="duplicate-on-one-line"),
        pytest.param(
            f"````markdown\n```\n{DIRECTIVE}\n````\n{DIRECTIVE}",
            [{}],
            id="backtick-fence",
        ),
        pytest.param(f"  ~~~ text\n{DIRECTIVE}\n  ~~~", [], id="tilde-fence"),
        pytest.param(f"```text\n{DIRECTIVE}", [], id="unclosed-fence"),
        pytest.param(f"> Example\n> {DIRECTIVE}\n> > {DIRECTIVE}", [], id="blockquote"),
        pytest.param(f'Example: "{DIRECTIVE}"', [], id="quoted-text"),
    ],
)
async def test_raw_directives_execute_only_through_the_executor(
    tmp_path: Path, body: str, expected_args: list[dict[str, Any]]
) -> None:
    tool = FakePermissionTool(risk_tier="safe")
    bus = EventBus()
    executed: list[ActionExecuted] = []
    denied: list[ActionDenied] = []

    async def record_execution(event: ActionExecuted) -> None:
        executed.append(event)

    async def record_denial(event: ActionDenied) -> None:
        denied.append(event)

    bus.subscribe(ActionExecuted, record_execution)
    bus.subscribe(ActionDenied, record_denial)
    runner = SkillRunner(registry=None, tool_registry={tool.name: tool}, bus=bus)
    runner._risk_evaluator_override = RiskTierEvaluator(SafetyConfig())
    skill = Skill(
        path=tmp_path / "SKILL.md",
        frontmatter=SkillFrontmatter(
            schema_version="1",
            name="directive_test",
            description="Check the raw directive boundary.",
            risk_policy=SkillRiskPolicy(default_tier="safe"),
        ),
        # The control makes every case sensitive to removing executor routing.
        body='TOOL: fake_write {"control": true}\n\n' + body,
        state=SkillLifecycleState.ACTIVE,
        body_hash="test",
        error=None,
    )

    result = await runner.run(skill)

    assert [step["args"] for step in result.steps if step["success"]] == [
        {"control": True},
        *expected_args,
    ]
    assert len(tool.calls) == len(executed) == 1 + len(expected_args)
    assert [event.trace_id for event in executed] == [call.trace_id for call in tool.calls]
    assert denied == []

    holds = stop_holds()
    trigger_id = "directive-test"
    holds.hold("trigger", trigger_id, reason="directive test")
    try:
        with autonomy_origin("trigger", trigger_id=trigger_id):
            blocked = await runner.run(skill)
    finally:
        holds.release("trigger", trigger_id)

    assert not blocked.success
    assert len(tool.calls) == len(executed) == len(denied) == 1 + len(expected_args)
    assert all(event.reason.startswith("stop-hold:") for event in denied)
