"""The chat translates every reason a turn without a working provider ends with."""

from __future__ import annotations

import re
from pathlib import Path

import dodaios.ui.web as web
from dodaios.agent_chat import turn_errors

_VIEW = Path(web.__file__).parent / "frontend/src/components/agentchat/turnError.ts"


def test_every_provider_down_reason_has_a_translation() -> None:
    table = _VIEW.read_text(encoding="utf-8").split("const PROVIDER_DOWN", 1)[1].split("];", 1)[0]
    starts = re.findall(r'^  \["([^"]+)", "\w+", (?:true|false)\],$', table, re.MULTILINE)
    reasons = {*turn_errors._PROVIDER_DOWN.values(), turn_errors._PROVIDER_DOWN_DEFAULT}  # noqa: SLF001
    reasons.discard(turn_errors.CONTEXT_FULL)  # has its own sentence, shared with the runtimes
    untranslated = [r for r in reasons if not any(r.startswith(start) for start in starts)]
    assert untranslated == []
