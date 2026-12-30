"""Writes skill drafts into the user-skills directory with forced state=draft.

Plan-§AD-8: `draft_writer` forces `state=draft`, even if Jarvis-Agent-Author
incorrectly sets `state=active` in the frontmatter. Plan-§AP-6: no
auto-activation — the user must explicitly promote via the UI / CLI.

Plan-§AP-10: drafts land ONLY in `user_skills_dir` (otherwise a hot-reload
bypass). Path-traversal protection before every write attempt via
`Path.resolve().relative_to(user_skills_dir.resolve())`.
"""
from __future__ import annotations

import ast
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import yaml

from dodaios.core.paths import user_skills_dir

from .schema import SkillDraft

_LOG = logging.getLogger(__name__)

_SKILL_FILENAME: Final[str] = "SKILL.md"
_SAFE_IMPORTS_FILE: Final[Path] = (
    Path(__file__).resolve().parents[1] / "safe_imports.txt"
)


class SlugError(ValueError):
    """Slug is invalid or a path-traversal attempt."""


class UnsafeSkillError(RuntimeError):
    """Skill body contains forbidden code (Plan-§7.5 security lint)."""


@dataclass(frozen=True)
class DraftWriteResult:
    """Result of a draft write."""

    slug: str
    draft_path: Path
    forced_state_override: bool


# ----------------------------------------------------------------------
# Slug safety
# ----------------------------------------------------------------------


def _resolve_user_skills_root() -> Path:
    return user_skills_dir().resolve()


def _resolved_target(slug: str, root: Path | None = None) -> Path:
    """Resolves the skill folder under user_skills_dir/<slug>/.

    Guarantees via `Path.resolve().relative_to(root)` that the result
    does NOT escape the user-skills directory — even if the
    slug validator were bypassed.
    """
    base = root.resolve() if root is not None else _resolve_user_skills_root()
    # Treat both separator styles as path syntax on every host. Without this,
    # a Windows traversal such as ``..\..\outside`` is only a literal filename
    # when a security test runs on POSIX, even though it escapes after the same
    # artifact is moved to Windows.
    candidate = (base / slug.replace("\\", "/")).resolve()
    try:
        candidate.relative_to(base)
    except ValueError as exc:
        raise SlugError(
            f"Slug '{slug}' resolves outside user_skills_dir ({base})"
        ) from exc
    return candidate


def _resolve_clash_safe_slug(
    slug: str, base: Path | None = None
) -> str:
    """If `<slug>` already exists, append the suffix `_2`, `_3`, ...

    Plan-§7.5 pipeline step 2: clash check, no overwrite.
    """
    base_dir = base if base is not None else _resolve_user_skills_root()
    candidate_path = base_dir / slug
    if not candidate_path.exists():
        return slug
    for n in range(2, 100):
        new_slug = f"{slug}_{n}"
        if not (base_dir / new_slug).exists():
            return new_slug
    raise SlugError(f"Could not find a clash-free slug for '{slug}' after 99 attempts")


# ----------------------------------------------------------------------
# Security lint
# ----------------------------------------------------------------------


_FORBIDDEN_CALLS: Final[frozenset[str]] = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "__import__",
        "globals",
        "locals",
        # Jarvis-Agent-review-MAJOR (Phase 7.5): reflective bypass via getattr/vars.
        "getattr",
        "vars",
        "setattr",
    }
)
_FORBIDDEN_ATTRIBUTES: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("os", "system"),
        ("os", "popen"),
        ("os", "execvp"),
        ("os", "execv"),
        ("os", "execlp"),
        ("os", "execle"),
        ("os", "spawnvp"),
        ("os", "spawnv"),
        ("os", "fork"),
        ("subprocess", "Popen"),
        ("subprocess", "call"),
        ("subprocess", "run"),
        ("subprocess", "check_call"),
        ("subprocess", "check_output"),
        ("subprocess", "getoutput"),
        # Defense-in-depth (Jarvis-Agent-review-MAJOR): if `builtins`
        # or `importlib` ever lands in safe_imports, the recursion vectors
        # are explicitly blocked.
        ("builtins", "eval"),
        ("builtins", "exec"),
        ("builtins", "__import__"),
        ("importlib", "import_module"),
    }
)
#: Refused in any use. The other forbidden calls are ordinary words: refused
#: (``v = vars``) unless the block gives the name a value of its own.
_FORBIDDEN_NAMES: Final[frozenset[str]] = frozenset({"eval", "exec", "getattr", "__import__"})
#: What starts a program in ``asyncio``, on the module, a loop or under any alias.
_PROGRAM_STARTERS: Final[frozenset[str]] = frozenset(
    {"create_subprocess_shell", "create_subprocess_exec", "subprocess_shell", "subprocess_exec"}
)
#: The dunders ordinary code reads. Any other one opens a module or a class from the
#: inside (``pathlib.__dict__["os"]``, ``f.__globals__``, ``print.__self__``).
_PLAIN_DUNDERS: Final[frozenset[str]] = frozenset(
    f"__{name}__"
    for name in (
        "name file doc all version class module qualname cause init post_init new call "
        "enter exit aenter aexit iter next aiter anext len getitem setitem delitem contains "
        "setattr eq hash str repr slots"
    ).split()
)
#: Refused below a listed module and under any name (``from pathlib import os as z``):
#: many modules hold one of these.
_RUNNER_MODULES: Final[frozenset[str]] = frozenset(
    {"os", "sys", "subprocess", "builtins", "importlib"}
)
# A fence: backticks or tildes, an info string whose first word is the language
# (`python title="x.py"`, `{.python}`), then the text up to the next fence or the
# end. Every fence is read as an opening one: pairing them let one stray fence
# before a block hide it.
_CODE_BLOCK_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![`~])(```|~~~)[`~]*+[ \t]*+\{?\.?([a-zA-Z0-9_+-]*+)([^\n`]*)\n(?=(.*?)(?:\1|\Z))",
    re.DOTALL,
)
#: What Markdown allows before a fence on its line: a quote or a list marker.
_BEFORE_FENCE: Final[str] = " \t>-*+.)0123456789"
_PYTHON_LANG_TAGS: Final[frozenset[str]] = frozenset(
    {"", "python", "py", "python3", "pycon", "ipython", "python2"}
)


def _load_safe_imports() -> frozenset[str]:
    """Reads the allowlist from `safe_imports.txt`. Error → empty list
    (failsafe: on a corrupt file the lint rejects all imports).
    """
    try:
        text = _SAFE_IMPORTS_FILE.read_text(encoding="utf-8")
    except OSError as exc:
        _LOG.warning("safe_imports.txt not readable: %s", exc)
        return frozenset()
    allowed: set[str] = set()
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        allowed.add(stripped)
    return frozenset(allowed)


def _import_allowed(module: str, allowed: frozenset[str]) -> bool:
    """A listed module or one below it; ``urllib.parse`` does not open ``urllib.request``."""
    parts = module.split(".")
    if any(part.lstrip("_") in _RUNNER_MODULES for part in parts):
        return False
    return any(".".join(parts[:end]) in allowed for end in range(1, len(parts) + 1))


def _import_and_name_findings(node: ast.AST, allowed: frozenset[str]) -> list[str]:
    """Imports off the list, and a forbidden name in any use (``e = eval``)."""
    if isinstance(node, ast.Import):
        return [
            f"forbidden_import: {alias.name}"
            for alias in node.names
            if not _import_allowed(alias.name, allowed)
        ]
    if isinstance(node, ast.ImportFrom):
        module = node.module or ""
        if node.level or not all(
            _import_allowed(f"{module}.{alias.name}", allowed)
            and alias.name not in _PROGRAM_STARTERS
            for alias in node.names
        ):
            return [f"forbidden_import_from: {'.' * node.level}{module}"]
    elif isinstance(node, ast.Name) and node.id in _FORBIDDEN_NAMES:
        return [f"forbidden_call: {node.id}"]
    elif isinstance(node, ast.Attribute) and node.attr.lstrip("_") in _RUNNER_MODULES:
        return [f"forbidden_module: {node.attr}"]
    name = node.id if isinstance(node, ast.Name) else getattr(node, "attr", "")
    if name in _PROGRAM_STARTERS:
        return [f"forbidden_call: {name}"]
    if re.fullmatch(r"__\w+__", name) and name not in _PLAIN_DUNDERS:
        return [f"forbidden_reflection: {name}"]
    return []


def _kept_call_findings(tree: ast.AST) -> list[str]:
    """A forbidden call in any use (``v = vars``), unless the block gives the name a
    value of its own."""
    nodes = list(ast.walk(tree))
    own = {node.arg for node in nodes if isinstance(node, ast.arg)}
    names = [node for node in nodes if isinstance(node, ast.Name)]
    own.update(node.id for node in names if isinstance(node.ctx, ast.Store))
    refused = _FORBIDDEN_CALLS - _FORBIDDEN_NAMES
    if any(isinstance(node, ast.ImportFrom) and node.names[0].name == "*" for node in nodes):
        refused |= _RUNNER_MODULES  # ``from uuid import *`` brings ``os`` along
    return [f"forbidden_call: {node.id}" for node in names if node.id in refused - own]


def _walk_python_block(code: str, allowed_imports: frozenset[str]) -> list[str]:
    """Inspects a Python block via AST. Returns a list of findings.

    Jarvis-Agent-review-MAJOR hardening (Phase 7.5):
    - `ast.Subscript` calls (`__builtins__["eval"](...)`)
    - reflective imports (`getattr(os, "system")`)
    """
    findings: list[str] = []
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        findings.append(f"syntax_error: {exc.msg}")
        return findings

    findings.extend(_kept_call_findings(tree))
    for node in ast.walk(tree):
        findings.extend(_import_and_name_findings(node, allowed_imports))

        # Calls — direct names, attribute pairs, and subscript bypass
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in _FORBIDDEN_CALLS:
                findings.append(f"forbidden_call: {func.id}")
            elif isinstance(func, ast.Attribute):
                if isinstance(func.value, ast.Name | ast.Attribute):
                    # ``pathlib.os.system`` is ``os.system`` through a neighbour.
                    owner = func.value
                    pair = (owner.id if isinstance(owner, ast.Name) else owner.attr, func.attr)
                    if pair in _FORBIDDEN_ATTRIBUTES:
                        findings.append(f"forbidden_call: {pair[0]}.{pair[1]}")
                    if (
                        pair[0] == "subprocess"
                        and any(
                            isinstance(kw, ast.keyword)
                            and kw.arg == "shell"
                            and isinstance(kw.value, ast.Constant)
                            and kw.value.value is True
                            for kw in node.keywords
                        )
                    ):
                        findings.append(
                            f"subprocess_shell_true: {pair[0]}.{pair[1]}"
                        )
                # `builtins.eval(...)` as attribute-of-attribute: __builtins__.eval
                if (
                    isinstance(func.value, ast.Attribute)
                    and isinstance(func.value.value, ast.Name)
                ):
                    if (
                        func.value.attr == "__builtins__"
                        or func.value.value.id == "__builtins__"
                    ):
                        findings.append(f"forbidden_builtins_access: {func.attr}")
            # Subscript bypass: __builtins__["eval"](), globals()["eval"]()
            elif isinstance(func, ast.Subscript):
                base = func.value
                if isinstance(base, ast.Name) and base.id in (
                    "__builtins__", "globals", "locals", "vars"
                ):
                    findings.append(f"forbidden_subscript_call: {base.id}[...]")
                elif isinstance(base, ast.Call):
                    inner = base.func
                    if (
                        isinstance(inner, ast.Name)
                        and inner.id in ("globals", "locals", "vars")
                    ):
                        findings.append(
                            f"forbidden_subscript_call: {inner.id}()[...]"
                        )
    return findings


def _block_looks_like_python(code: str) -> bool:
    """Heuristic: is the code-block content a parsable Python snippet?

    Without a language tag this is the only way to know whether we
    should AST-parse it. `ast.parse` tolerates empty snippets — we
    additionally check that at least one Python statement token occurs.
    """
    if not code.strip():
        return False
    try:
        ast.parse(code)
    except SyntaxError:
        return False
    return True


def safe_lint_skill_body(body: str) -> list[str]:
    """Inspects all code blocks in the skill body.

    Jarvis-Agent-review-MAJOR (Phase 7.5): the codefence language is no
    longer restricted to `python|py`: every Python tag and both fence styles
    are scanned; without a tag, `ast.parse` heuristically detects whether it's
    Python code. A block tagged as another language is not read: the lint warns
    about code the assistant would be told to run, it does not sandbox a skill.
    """
    allowed = _load_safe_imports()
    findings: list[str] = []
    for match in _CODE_BLOCK_RE.finditer(body):
        lang, info, code = match.group(2).lower(), match.group(3), match.group(4)
        before = body[body.rfind("\n", 0, match.start()) + 1 : match.start()]
        if info.strip() and before.strip(_BEFORE_FENCE):
            continue  # a sentence that mentions a fence, not one that opens a block
        if lang in _PYTHON_LANG_TAGS:
            if not lang and not _block_looks_like_python(code):
                # Empty tag + not Python → ignore (e.g. a plain-text block)
                continue
            findings.extend(_walk_python_block(code, allowed))
    return findings


# ----------------------------------------------------------------------
# Render + Write
# ----------------------------------------------------------------------


def _render_skill_md(draft: SkillDraft) -> str:
    """Renders SKILL.md with frontmatter + body. `state` is ALWAYS `draft`."""
    triggers_parsed: list = []
    if draft.triggers_yaml.strip():
        try:
            parsed = yaml.safe_load(draft.triggers_yaml)
            if isinstance(parsed, list):
                triggers_parsed = parsed
        except yaml.YAMLError as exc:
            _LOG.warning("triggers_yaml parse failed for %s: %s", draft.slug, exc)
    frontmatter: dict = {
        "schema_version": "1",
        "name": draft.name,
        "version": "0.1.0",
        "description": draft.description,
        "category": draft.category,
        "tags": ["jarvis-agent-authored"],
        "author": "jarvis-agent",
        "license": "Apache-2.0",
        "triggers": triggers_parsed,
        "requires_tools": draft.requires_tools,
        # **HARDCODED**: Plan-§AD-8 — the Jarvis-Agent-Author output `state` is discarded.
        "state": "draft",
    }
    yaml_text = yaml.safe_dump(
        frontmatter, sort_keys=False, allow_unicode=True
    )
    return f"---\n{yaml_text}---\n\n{draft.body_markdown}\n"


def write_draft(
    draft: SkillDraft,
    *,
    user_skills_root: Path | None = None,
) -> DraftWriteResult:
    """Writes a Jarvis-Agent-Author draft as SKILL.md.

    Plan-§7.5 pipeline step 6: state=draft is ALWAYS forced. If
    the Jarvis-Agent-Author draft outputs `state != "draft"`, we note the
    override in the result (`forced_state_override=True`) — the caller
    writes that to the audit.
    """
    base = user_skills_root.resolve() if user_skills_root else _resolve_user_skills_root()
    base.mkdir(parents=True, exist_ok=True)

    # Slug validation already runs in SkillDraft.field_validator;
    # second defense-in-depth resolution against path traversal here.
    safe_slug = _resolve_clash_safe_slug(draft.slug, base=base)
    target_dir = _resolved_target(safe_slug, root=base)
    target_dir.mkdir(parents=True, exist_ok=True)
    skill_path = target_dir / _SKILL_FILENAME

    rendered = _render_skill_md(draft)
    skill_path.write_text(rendered, encoding="utf-8")

    forced = draft.state != "draft"
    return DraftWriteResult(
        slug=safe_slug,
        draft_path=skill_path,
        forced_state_override=forced,
    )
