"""Tests for the skill-authoring pipeline (Phase 7.5).

Plan acceptance criteria §7.5:
- Spawn produces a valid SKILL.md in draft state
- state=draft is forced even when a Jarvis-Agent wrongly writes `active`
- Validation retry works with concrete Pydantic feedback
- Name clash produces a suffix, no overwrite
- Draft skill doesn't trigger (negative test with TriggerMatcher)
- Audit entry contains an iterations counter
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
import yaml

from dodaios.core.self_mod import SelfModAudit
from dodaios.skills.authoring import (
    SkillDraft,
    safe_lint_skill_body,
    write_draft,
)
from dodaios.skills.authoring.draft_writer import SlugError

# ----------------------------------------------------------------------
# Fixtures
# ----------------------------------------------------------------------


@pytest.fixture
def audit(tmp_path: Path) -> SelfModAudit:
    return SelfModAudit(path=tmp_path / "audit.log")


@pytest.fixture
def user_skills_root(tmp_path: Path) -> Path:
    root = tmp_path / "user_skills"
    root.mkdir()
    return root


def _draft(**overrides) -> SkillDraft:
    defaults: dict = dict(
        slug="spotify-auto-pause",
        name="Spotify Auto-Pause",
        description="Pauses Spotify when the user talks.",
        intent="user wants spotify auto-pause",
        triggers_yaml="[{type: voice, pattern: '^pause spotify'}]",
        requires_tools=["run-shell"],
        body_markdown="## Spotify Auto-Pause\n\nThis skill ...",
        state="draft",
    )
    defaults.update(overrides)
    return SkillDraft(**defaults)


def _good_response_json(**overrides) -> str:
    payload = _draft(**overrides).model_dump()
    return json.dumps(payload, ensure_ascii=False)


# ----------------------------------------------------------------------
# SkillDraft schema (Plan-§AD-9 + slug hardening)
# ----------------------------------------------------------------------


class TestSkillDraftSchema:
    def test_valid_draft_passes(self) -> None:
        draft = _draft()
        assert draft.slug == "spotify-auto-pause"

    def test_slug_traversal_rejected(self) -> None:
        from pydantic import ValidationError as PydanticValidationError

        with pytest.raises(PydanticValidationError):
            SkillDraft(
                slug="../../etc/passwd",
                name="x",
                description="x",
                intent="x",
                body_markdown="x",
            )

    def test_slug_special_chars_rejected(self) -> None:
        from pydantic import ValidationError as PydanticValidationError

        with pytest.raises(PydanticValidationError):
            SkillDraft(
                slug="some/slash",
                name="x",
                description="x",
                intent="x",
                body_markdown="x",
            )

    def test_slug_normalized_lowercase(self) -> None:
        draft = SkillDraft(
            slug="MIXED-Case",
            name="x",
            description="x",
            intent="x",
            body_markdown="x",
        )
        assert draft.slug == "mixed-case"


# ----------------------------------------------------------------------
# write_draft — state=draft enforcement (Plan-§AD-8)
# ----------------------------------------------------------------------


class TestWriteDraft:
    def test_writes_skill_md_with_state_draft(
        self, user_skills_root: Path
    ) -> None:
        draft = _draft()
        result = write_draft(draft, user_skills_root=user_skills_root)
        assert result.draft_path.exists()
        text = result.draft_path.read_text(encoding="utf-8")
        # Parse frontmatter
        fm_text = text.split("---", 2)[1]
        fm = yaml.safe_load(fm_text)
        assert fm["state"] == "draft"
        assert fm["name"] == "Spotify Auto-Pause"

    def test_state_active_in_draft_is_forced_to_draft(
        self, user_skills_root: Path
    ) -> None:
        """Plan-§AD-8: Jarvis-Agent output state="active" is unconditionally
        overwritten to "draft" when writing.
        """
        draft = _draft(state="active")
        result = write_draft(draft, user_skills_root=user_skills_root)
        assert result.forced_state_override is True
        text = result.draft_path.read_text(encoding="utf-8")
        fm = yaml.safe_load(text.split("---", 2)[1])
        assert fm["state"] == "draft"

    def test_clash_creates_suffix(self, user_skills_root: Path) -> None:
        draft = _draft()
        first = write_draft(draft, user_skills_root=user_skills_root)
        second = write_draft(draft, user_skills_root=user_skills_root)
        assert first.slug == "spotify-auto-pause"
        assert second.slug == "spotify-auto-pause_2"
        # Both exist
        assert first.draft_path.exists()
        assert second.draft_path.exists()
        # The first one was NOT overwritten
        assert (user_skills_root / "spotify-auto-pause" / "SKILL.md").exists()


# ----------------------------------------------------------------------
# Path-Traversal-Defense
# ----------------------------------------------------------------------


class TestPathTraversalDefense:
    def test_resolved_target_blocks_traversal(
        self, user_skills_root: Path
    ) -> None:
        from dodaios.skills.authoring.draft_writer import _resolved_target

        with pytest.raises(SlugError):
            _resolved_target("../etc/passwd", root=user_skills_root)

    def test_traversal_via_dotdot_in_resolved(
        self, user_skills_root: Path
    ) -> None:
        from dodaios.skills.authoring.draft_writer import _resolved_target

        with pytest.raises(SlugError):
            _resolved_target("..\\..\\windows\\system32", root=user_skills_root)


# ----------------------------------------------------------------------
# safe_lint_skill_body (Plan-§7.5 security lint)
# ----------------------------------------------------------------------


class TestSafeLint:
    def test_clean_body_no_findings(self) -> None:
        body = "## Title\n\n```python\nimport json\nimport re\n```"
        assert safe_lint_skill_body(body) == []

    def test_eval_blocked(self) -> None:
        body = "## Title\n\n```python\neval('1+1')\n```"
        assert "forbidden_call: eval" in safe_lint_skill_body(body)

    def test_exec_blocked(self) -> None:
        body = "## Title\n\n```python\nexec('print(1)')\n```"
        assert "forbidden_call: exec" in safe_lint_skill_body(body)

    def test_os_system_blocked(self) -> None:
        body = "```python\nimport os\nos.system('rm -rf /')\n```"
        findings = safe_lint_skill_body(body)
        assert any("forbidden_call: os.system" in f for f in findings)

    def test_subprocess_shell_true_blocked(self) -> None:
        body = (
            "```python\nimport subprocess\n"
            "subprocess.run('ls', shell=True)\n```"
        )
        findings = safe_lint_skill_body(body)
        assert any("subprocess_shell_true" in f for f in findings)

    def test_forbidden_import(self) -> None:
        body = "```python\nimport ctypes\n```"
        findings = safe_lint_skill_body(body)
        assert any("forbidden_import" in f for f in findings)

    def test_no_python_block_no_findings(self) -> None:
        body = "## Pure Markdown\n\nNo code here."
        assert safe_lint_skill_body(body) == []

    # Sub-Agent-Review-MAJOR-Hardening (Phase 7.5)

    def test_codefence_python3_tag_caught(self) -> None:
        body = "```python3\neval('boom')\n```"
        assert "forbidden_call: eval" in safe_lint_skill_body(body)

    def test_codefence_no_lang_python_caught(self) -> None:
        body = "```\nimport os\nos.system('whoami')\n```"
        findings = safe_lint_skill_body(body)
        assert any("os.system" in f for f in findings)

    def test_tilde_fence_caught(self) -> None:
        body = "~~~python\neval('boom')\n~~~"
        assert "forbidden_call: eval" in safe_lint_skill_body(body)

    def test_getattr_bypass_caught(self) -> None:
        body = (
            "```python\n"
            "fn = getattr(__builtins__, 'eval')\n"
            "fn('1+1')\n"
            "```"
        )
        findings = safe_lint_skill_body(body)
        assert any("forbidden_call: getattr" in f for f in findings)

    def test_subscript_builtins_bypass_caught(self) -> None:
        body = (
            "```python\n"
            "__builtins__['eval']('1+1')\n"
            "```"
        )
        findings = safe_lint_skill_body(body)
        assert any("forbidden_subscript_call" in f for f in findings)

    def test_globals_subscript_bypass_caught(self) -> None:
        body = (
            "```python\n"
            "globals()['eval']('boom')\n"
            "```"
        )
        findings = safe_lint_skill_body(body)
        assert any("forbidden_subscript_call" in f for f in findings)

    def test_os_exec_blocked(self) -> None:
        body = "```python\nimport os\nos.execvp('/bin/sh', ['sh'])\n```"
        findings = safe_lint_skill_body(body)
        assert any("os.execvp" in f for f in findings)

    def test_plain_text_codefence_ignored(self) -> None:
        """A codefence with a language tag that is NOT Python (e.g. `bash`,
        `json`) is NOT AST-parsed."""
        body = "```bash\necho 'eval is just a word here'\n```"
        assert safe_lint_skill_body(body) == []


_FENCE = "```"


@pytest.mark.parametrize(
    "body",
    [
        f'{_FENCE}python title="x.py"\nimport os\nos.system("id")\n{_FENCE}',
        f'{_FENCE}{{.python}}\nimport os\nos.system("id")\n{_FENCE}',
        f'{_FENCE}python\nimport os\nos.system("id")\n',
        f'{_FENCE}python\ne = eval\ne("1")\n{_FENCE}',
        f"{_FENCE}python\nimport asyncio\nasyncio.create_subprocess_shell('id')\n{_FENCE}",
        f'{_FENCE}python\nimport pathlib\npathlib.os.system("id")\n{_FENCE}',
        f"{_FENCE}python\nimport urllib.request\n{_FENCE}",
        f"{_FENCE}python\nfrom urllib import request\n{_FENCE}",
        f"{_FENCE}python\nfrom . import helper\n{_FENCE}",
        f'{_FENCE}python\nfrom pathlib import os as z\nz.system("id")\n{_FENCE}',
        f'{_FENCE}python\nimport pathlib as p\nq = p.os\nq.system("id")\n{_FENCE}',
        f"{_FENCE}python\nimport random\nr = random._os\n{_FENCE}",
        f'{_FENCE}python\nimport pathlib\npathlib.__dict__["os"].system("id")\n{_FENCE}',
        f'{_FENCE}python\nimport json\njson.dumps.__globals__["x"]\n{_FENCE}',
        f'{_FENCE}python\nb = __builtins__\nb["eval"]("1")\n{_FENCE}',
        f"{_FENCE}python\nprint.__self__\n{_FENCE}",
        f'{_FENCE}python\nimport pathlib\ng = getattr\ng(pathlib, "os")\n{_FENCE}',
        f'{_FENCE}python\nimport asyncio as a\na.create_subprocess_shell("id")\n{_FENCE}',
        f"{_FENCE}python\nfrom asyncio import create_subprocess_exec as run\n{_FENCE}",
        f'{_FENCE}python\nimport asyncio\nloop = asyncio.new_event_loop()\n'
        f'loop.subprocess_shell(object, "id")\n{_FENCE}',
        f'{_FENCE}python\nfrom asyncio import *\ncreate_subprocess_shell("id")\n{_FENCE}',
        f'{_FENCE}python\nfrom uuid import *\no = os\no.system("id")\n{_FENCE}',
        f'{_FENCE}python\nimport pathlib\nv = vars\nv(pathlib)["os"].system("id")\n{_FENCE}',
        f'{_FENCE}python\nfor g in [globals]:\n    g()["__builtins__"].eval("1")\n{_FENCE}',
        f"Use {_FENCE} to open a block.\n\n{_FENCE}python\nimport os\n{_FENCE}",
        f"{_FENCE}text\nnever closed\n\n{_FENCE}python\nimport os\n{_FENCE}",
        f"Text {_FENCE}python\nimport os\n{_FENCE}",
    ],
    ids=[
        "info-string", "attribute-tag", "unclosed", "alias", "asyncio", "module-os",
        "sibling", "sibling-from", "relative", "module-renamed", "module-kept", "private-name",
        "module-dict", "function-globals", "builtins-kept", "builtin-self", "getattr-kept",
        "asyncio-renamed", "asyncio-from", "loop", "asyncio-star", "os-star",
        "vars-kept", "globals-in-a-list", "fence-in-a-sentence", "unclosed-before", "behind-text",
    ],
)
def test_the_promote_lint_reads_the_code_not_its_spelling(body: str) -> None:
    assert safe_lint_skill_body(body)


@pytest.mark.parametrize(
    "body",
    [
        f"{_FENCE}python\nfrom urllib.parse import quote\nimport urllib.parse, json\n{_FENCE}",
        f"{_FENCE}bash\nnpm install\n{_FENCE}\n\n{_FENCE}json\n{{\"a\": 1}}\n{_FENCE}",
        "Always tag a block (`` ```python ``, `` ```bash ``).\n\n   indented text\n",
        f"Use {_FENCE}python to open a block.\nThen write.\n",
        f"{_FENCE}python\nimport random\nprint(random.choice([1]))\n{_FENCE}\n\nThen run it.\n",
        f"{_FENCE}python\nclass A(B):\n    def __init__(self):\n        super().__init__()\n\n"
        f'if __name__ == "__main__":\n    print(type(A()).__name__, __file__)\n{_FENCE}',
        f"{_FENCE}python\nfrom math import *\nprint(sqrt(2))\n{_FENCE}",
        f"{_FENCE}python\nimport asyncio\nvars = {{}}\n\ndef fill(text, locals):\n"
        f"    return text.format(**locals, **vars)\n\nasyncio.run(asyncio.sleep(1))\n{_FENCE}",
    ],
)
def test_the_promote_lint_leaves_ordinary_blocks_alone(body: str) -> None:
    assert safe_lint_skill_body(body) == []


def test_the_promote_lint_reads_a_long_odd_text_quickly() -> None:
    started = time.perf_counter()
    for body in (_FENCE * 20_000, _FENCE + " " * 60_000, f"{_FENCE}\n~~~\n" * 10_000):
        safe_lint_skill_body(body)
    assert time.perf_counter() - started < 10
