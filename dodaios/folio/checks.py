"""The judge of a Folio change, and the checks it learns to reuse.

A change is judged in Python, by commands the coding agent cannot talk its
way around:

1. :func:`dodaios.self_build.code.judge.guard`: nothing protected was touched
   (CI config, deployment, secrets, instruction files).
2. The **stored checks** of the project that apply to the changed paths.
3. The commands the agent says it checked its change with (``CHECK:`` lines
   of its summary). Each is run here once; one that fails is an objection.
4. The project's own test command, read from its files before the run. Where
   CI runs that suite on the pull request and a scoped check above covered the
   change, the full run is left to CI (a large suite would otherwise run for
   every change on the person's computer). A suite that does not finish within
   the time limit is remembered as too slow for a local run (``slow_suite``)
   and left to CI from then on.

**Reusable checks.** A ``CHECK:`` command that passed is stored as a
*candidate* with the area it covered (:func:`area`, the folder of the change).
When a change it passed is merged, the candidate becomes *active* for the area
of that merged change: every later change in that area is judged with it before
anything else, so a mistake a check caught once is caught again without anyone
remembering it. The run that first named it need not be that run
(:func:`proved`), and its change may have lain elsewhere. Only the version of
the change that was merged counts: a command the run named for an earlier
version, which a later version failed or left out, is not kept, and a merge of
another commit than the one the judge passed (one somebody pushed or added
since, or the agent's own pull request) keeps none. A check is archived by the
failure that puts its failures :data:`ARCHIVE_AFTER_FAILS` above its passes.

A stored command is run without a shell, and only when it starts with a known
test or lint runner, asks it for a check (never for an install, a publish or
another program) and holds no shell syntax (:func:`safe`). It was written by a
coding agent, so it gets no more room than that. The project's own tests are
the agent's code as well: this limits the command, not what a test does.
"""

from __future__ import annotations

import contextlib
import os
import re
import shlex
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Final

from dodaios.self_build.code import commands, gitcmd, judge

from .store import Check, FolioStore

CHECK_TIMEOUT_S: Final[float] = 15 * 60.0
SUITE_TIMEOUT_S: Final[float] = 20 * 60.0
MAX_HARVEST: Final[int] = 4
#: A check that failed this often more than it passed is archived.
ARCHIVE_AFTER_FAILS: Final[int] = 3

_CHECK_LINE: Final[re.Pattern[str]] = re.compile(r"(?m)^\s*(?:[-*]\s*)?CHECK:\s*`?([^`\n]+?)`?\s*$")
#: Shell syntax, and the folder above in any form ("./..." is go's word for all packages).
_SHELL: Final[re.Pattern[str]] = re.compile(r"[;&|<>`$\n\r%!^()]|(?<![\w.])\.\.(?![\w.])")
#: An argument that leads out of the project, whatever stands before the path in it:
#: "/x", "~/x", "C:x", "--out=/x", "html:/x", "-o/x", "-o../x", "https://x".
_OUTSIDE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[^\w.*?\[\]}-])[/\\~]|^-\w+(?:[/\\~]|\.\.)|(?:^|[\s=,\"'])[A-Za-z]:"
)
#: The line :func:`run_command` writes for a command that passed.
_PASSED: Final[re.Pattern[str]] = re.compile(r"^`(?P<command>.+)` passed in \d+ s$")
_PYTHON_TOOLS: Final[frozenset[str]] = frozenset(
    "pytest unittest doctest ruff mypy py_compile compileall coverage black flake8 pylint isort "
    "pyright basedpyright ty bandit vulture codespell yamllint pydocstyle doc8 deptry "
    "lint-imports pre-commit mkdocs sphinx-build".split()
)
_JS_TOOLS: Final[frozenset[str]] = frozenset(
    "vitest jest mocha ava jasmine karma tsc tsd vue-tsc svelte-check eslint oxlint xo standard "
    "prettier stylelint biome markdownlint cspell knip playwright cypress nx turbo pyright "
    "vite next nuxt astro react-scripts vue-cli-service ng webpack".split()
)
#: The first words of a tool that does more than check. Exactly: a runner that knows
#: ``publish`` also knows ``publis``, ``pub`` and ``p``.
_FIRST_WORDS: Final[dict[str, frozenset[str]]] = {
    "ruff": frozenset({"check", "format"}),
    "ty": frozenset({"check"}),
    "pre-commit": frozenset({"run"}),
    "mkdocs": frozenset({"build"}),
    "vite": frozenset({"build"}),
    "next": frozenset({"build", "lint"}),
    "nuxt": frozenset({"build", "typecheck"}),
    "astro": frozenset({"build", "check"}),
    "react-scripts": frozenset({"build", "test"}),
    "vue-cli-service": frozenset({"build", "lint", "test:unit", "test:e2e"}),
    "ng": frozenset({"build", "lint", "test"}),
    "webpack": frozenset({"build"}),
    "karma": frozenset({"start"}),
    "playwright": frozenset({"test"}),
    "cypress": frozenset({"run", "verify"}),
    "go": frozenset({"test", "vet", "fmt", "build", "mod"}),
    "cargo": frozenset("test t nextest clippy fmt check c build b bench doc deny machete".split()),
    "coverage": frozenset({"run", "report", "xml", "html", "json", "lcov", "combine"}),
}
#: The words that need a second one.
_SECOND_WORDS: Final[dict[str, tuple[str, ...]]] = {
    "cargo nextest": ("run", "list"),
    "cargo deny": ("check",),
    "go mod": ("verify",),
}
#: Options of these tools that install, upload or delete something or name a program to run,
#: without their dashes. An abbreviation counts as the whole word. Other options stay free.
_NEVER_OPTIONS: Final[dict[str, tuple[str, ...]]] = {
    "mypy": ("python-executable", "install-types", "non-interactive"),
    "pyright": ("pythonpath",),
    "basedpyright": ("pythonpath",),
    "pylint": ("init-hook",),
    "cargo": ("config",),
    "cypress": ("record", "browser", "b"),
    "eslint": ("init", "inspect-config", "mcp"),
}
#: The options pytest may get. Every plugin adds its own, so no list of the harmful ones ends.
_PYTEST_OPTIONS: Final[frozenset[str]] = frozenset(
    "exitfirst maxfail strict strict-config strict-markers capture runxfail lf last-failed ff "
    "failed-first nf new-first cache-clear cache-show lfnf last-failed-no-failures sw stepwise "
    "sw-skip stepwise-skip durations durations-min verbose verbosity quiet no-header no-summary "
    "disable-warnings disable-pytest-warnings showlocals no-showlocals tb show-capture full-trace "
    "color code-highlight junit-xml junitxml junit-prefix max-warnings collect-only co pyargs "
    "ignore ignore-glob deselect confcutdir noconftest rootdir config-file override-ini "
    "continue-on-collection-errors import-mode doctest-modules doctest-glob doctest-report "
    "doctest-ignore-import-errors doctest-continue-on-failure assert setup-show setup-only "
    "setup-plan trace-config fixtures markers log-level log-cli-level log-file log-file-level "
    "log-disable "
    # Of plugins, and those projects define for themselves.
    "cov cov-report cov-config cov-fail-under cov-branch cov-append cov-context cov-reset "
    "no-cov no-cov-on-fail numprocesses maxprocesses dist timeout timeout-method asyncio-mode "
    "anyio-mode reruns reruns-delay only-rerun forked randomly-seed random-order "
    "random-order-seed hypothesis-seed hypothesis-profile hypothesis-show-statistics "
    "benchmark-only benchmark-skip benchmark-disable benchmark-enable benchmark-json ds dc "
    "reuse-db create-db no-migrations nomigrations migrations snapshot-update inline-snapshot "
    "browser headed splits group picked testmon html self-contained-html "
    "mypy ruff ruff-format flake8 pylint black nbval nbval-lax nbmake unit functional run-e2e all "
    "fast gpu "
    "count slow runslow run-slow integration run-integration e2e disable-socket".split()
)
#: Its short ones: "-xvs", "-qra", "-n4", "-p no:cacheprovider".
_PYTEST_SHORT: Final[re.Pattern[str]] = re.compile(
    r"-[qvxsl]*(?:r\w*|n\w*|W\w*|p(?:no:\w+)?|[kmco])?"
)
#: The options go may get: too many of the others hand one on to a compiler or a linker.
_GO_OPTIONS: Final[frozenset[str]] = frozenset(
    "v race short cover failfast json x n a o count timeout run skip bench benchmem benchtime cpu "
    "parallel p shuffle fuzz fuzztime tags mod covermode coverpkg coverprofile vet trimpath "
    "buildvcs list fullpath msan asan args".split()
)
#: Runners that run scripts, targets or sessions the project names, with the options they
#: may get ("=" takes a value, "#" a number if one follows). Anything else is refused: their
#: options can name a shell, another project or a program.
_NAMED: Final[dict[str, str]] = {
    "npm": "-s --silent --if-present --workspaces --prefix= -w= --workspace=",
    "pnpm": "-s --silent --if-present -r --recursive -w -C= --dir= -F= --filter=",
    "yarn": "-s --silent --cwd=",
    "bun": "--silent --cwd= --filter=",
    "npx": "--no --no-install -y --yes",  # resolve() keeps "yes" from installing anything
    "composer": "-q --quiet -n --no-interaction",
    "make": "-j# --jobs# -k -s -B -O --silent --keep-going --always-make --output-sync "
    "--no-print-directory -C=",
    "just": "-q --quiet",
    "poe": "-q --quiet",
    "invoke": "-e --echo",
    "inv": "-e --echo",
    "rake": "-q -s --quiet --silent --trace",
    "gradle": "-q --quiet -i --info -s --stacktrace -S --full-stacktrace -w --warn --offline "
    "--no-daemon --continue --parallel --no-parallel --max-workers= --build-cache "
    "--no-build-cache --configuration-cache --no-configuration-cache --rerun-tasks --console= "
    "--warning-mode= --tests= -x= -p= --project-dir=",
    "mvn": "-q -B -o -e -X -U -am -ntp -fae -ff --batch-mode --offline --no-transfer-progress "
    "--fail-at-end --fail-fast -T= --threads= -P= -pl= -f= --file= -DskipTests -DskipITs "
    "-Dtest= -Dit.test= -DfailIfNoTests= -Dsurefire.failIfNoSpecifiedTests= "
    "-Dmaven.test.failure.ignore= -Dstyle.color=",
    "dotnet": "-c= --configuration= -f= --framework= --filter= -v= --verbosity= --no-restore "
    "--no-build --nologo --verify-no-changes -warnaserror -l= --logger= --collect= --blame "
    "--results-directory=",
    "tox": "-q -v -r --recreate -e= -f= -p= --parallel",
    "nox": "-r -R -l --list -s= -rs= -e= -t= -k= -p= --python= --session= --sessions= --no-install",
    "nx": "--all --base= --head= --parallel# --projects= -p= --exclude= --files= --fix "
    "--configuration= -c= --skip-nx-cache --skipNxCache --nx-bail --nxBail --verbose "
    "--output-style= --outputStyle= --uncommitted --untracked",
    "turbo": "--filter= -F= --concurrency= --continue --dry --dry-run --force --no-cache --only "
    "--parallel --affected --summarize --output-logs= --log-order= --log-prefix= --ui= "
    "--env-mode= --cwd=",
    "coverage": "--branch -p --parallel-mode -a --append --source= --omit= --include= --rcfile= "
    "--data-file= --context= --concurrency=",
}
#: The options of nx that name targets: "-t lint test", "--target=lint", "--targets=lint,test".
_TARGETS: Final[tuple[str, ...]] = ("-t", "--target", "--targets")
#: What ``uv run`` may get before the tool; the second line takes a value.
_UV_SWITCHES: Final[frozenset[str]] = frozenset(
    "-q --quiet --dev --no-dev --only-dev --all-extras --all-groups --no-default-groups "
    "--no-progress --offline --frozen --locked --no-sync --isolated".split()
)
_UV_NAMES: Final[frozenset[str]] = frozenset(
    "--group --extra --package --only-group --no-group --python --directory --project".split()
)
#: These hand everything after the name on to the script or tool.
_PASS_ON: Final[frozenset[str]] = frozenset({"pnpm", "yarn", "bun", "npx", "composer", "poe"})
#: Every word these get is a target, a task or a session, not the first one alone.
_ALL_NAMES: Final[frozenset[str]] = frozenset(
    {"make", "just", "rake", "invoke", "inv", "nox", "gradle", "mvn"}
)
#: "-j4", "-T1C", "-Pci": a short option with its value.
_ATTACHED: Final[re.Pattern[str]] = re.compile(r"(-[jTP])(\w[\w.-]*)")
#: What make and rake may be told: a number, or which tests to run ("TESTS=tests/a.py").
_VARIABLE: Final[re.Pattern[str]] = re.compile(
    r"\w+=\d*|(?:TEST(?:S|_?(?:FILE|PATH|DIR|NAME|CASE|FILTER|PATTERN|SUITE)S?)?|FILTER|PKGS?|"
    r"PACKAGES?)=[\w./][\w./:*-]*"
)
#: The Android plugin names its tasks after the build variant: "assembleRelease".
_VARIANT: Final[re.Pattern[str]] = re.compile(
    r"^((?:[\w-]*:)*(?:assemble|bundle|check|compile|lint|test)\w*?)Release(?=[A-Z]|$)"
)
#: A script, target or session that checks, as projects name them.
_CHECK_NAME: Final[re.Pattern[str]] = re.compile(
    r"(?:[\w.:-]*[:._-])?(?:tests?|specs?|units?|e2e|integration|smoke|sanity|regression|"
    r"acceptance|functional|contracts?|doctests?|bench(?:mark)?s?|a11y|lint(?:er|ing)?|checks?|"
    r"types?|typings|typechecks?|tsc|vet|clippy|fmt|formats?|verify|validate|clean|compile|"
    r"assemble|bundle|dist|build|package|size|spell(?:check|ing)?|"
    r"coverage|cov|ci|all|qa|quality|style|cs|stan|static|analy[sz]e|analysis|"
    # The tools these scripts are named after.
    r"pytest|ruff|mypy|pyright|flake8|pylint|black|isort|vitest|jest|mocha|ava|karma|playwright|"
    r"cypress|eslint|prettier|stylelint|biome|knip|phpunit|pest|phpstan|psalm|phpcs|pint|detekt|"
    r"ktlint|spotless|checkstyle|spotbugs|pmd|rubocop|rspec|minitest|staticcheck|shellcheck)"
    r"(?:[:._-][\w.:-]*)?"
)
_NEVER_NAME: Final[re.Pattern[str]] = re.compile(r"publish|release|deploy|upload|install|push")
#: Where a project says which Python it wants. A version only, nothing that names a program.
_PYTHON_WANTED: Final[dict[str, re.Pattern[str]]] = {
    ".python-version": re.compile(r"\A\s*(\d[\d.]*)\s*\Z"),
    "pyproject.toml": re.compile(r"(?m)^\s*requires-python\s*=\s*[\"']([\d\s.,*<>=!~]+)[\"']"),
}
_PYTHONS: Final[frozenset[str]] = frozenset({"python", "python3", "py"})
_VENVS: Final[tuple[str, ...]] = (".venv", "venv", "env")


def split(command: str) -> list[str]:
    try:
        return shlex.split(command, posix=True)
    except ValueError:  # unbalanced quotes: not a command Folio runs
        return []


def _after_uv(argv: list[str]) -> tuple[list[tuple[str, str]], list[str]]:
    """``(options, command)`` of ``uv run [options] command``; no command when refused."""
    options: list[tuple[str, str]] = []
    rest = argv[2:]
    while rest and rest[0].startswith("-") and rest[0] != "-m":
        name, given, value = rest.pop(0).partition("=")
        if name == "--":
            break
        name = "--python" if name == "-p" else name
        if name in _UV_NAMES:
            value = value if given else "".join(rest[:1])
            rest = rest if given else rest[1:]
        elif given or name not in _UV_SWITCHES:
            return [], []
        if name == "--python" and not re.fullmatch(r"\d+(?:\.\d+)*", value):
            return [], []  # a version, never a program
        options.append((name, value))
    return options, ["python", *rest] if rest[:1] == ["-m"] else rest


def _may_give(runner: str, arg: str, rest: list[str]) -> bool:
    """May the runner get the option ``arg``? A value that follows is taken off ``rest``."""
    options = _NAMED[runner].split()
    attached = _ATTACHED.fullmatch(arg)
    name, given, value = (attached[1], "=", attached[2]) if attached else arg.partition("=")
    if arg in options:
        return True
    if f"{name}#" in options:
        if not given and rest and rest[0].isdecimal():
            rest.pop(0)
        return not given or value.isdecimal()
    if f"{name}=" not in options:
        return False
    if not given:
        value = rest.pop(0) if rest else ""
    # The session of a runner or a profile may publish. A folder, a workspace, a test or a
    # configuration ("Release") is only called so.
    session = runner in ("tox", "nox") or name == "-P"
    return bool(value) and not (session and _NEVER_NAME.search(value.lower()))


def _own_words(runner: str, args: list[str]) -> list[str] | None:
    """The words of ``args`` the runner reads as names; ``None`` for an option it may not get."""
    words: list[str] = []
    rest = list(args)
    while rest:
        arg = rest.pop(0)
        if arg == "--":
            break
        if not arg.startswith("-"):
            if arg[:1] == "@":  # a file of options, to dotnet
                return None
            if runner in ("make", "rake") and _VARIABLE.fullmatch(arg):
                continue
            words += arg.split(",") if runner == "nx" else [arg]  # "-t lint,test"
            if runner in _PASS_ON and arg not in ("run", "run-script"):
                break
        elif runner == "nx" and arg.partition("=")[0] in _TARGETS:
            words += arg.split("=", 1)[1].split(",") if "=" in arg else []
        elif not _may_give(runner, arg, rest):
            return None
    return words


def _checks(name: str) -> bool:
    """Does a project mean a check by this script, target or session?"""
    name = re.sub(r"(?<=[a-z])(?=[A-Z])", "-", name).lower()  # spotlessCheck
    return bool(_CHECK_NAME.fullmatch(name)) and not _NEVER_NAME.search(name)


def _may_get(tool: str, option: str) -> bool:
    """May a test or lint tool get this option?"""
    name = option.partition("=")[0]
    if tool == "pytest" and not name.startswith("--"):
        return _PYTEST_SHORT.fullmatch(name) is not None
    name = name.lstrip("-")
    allowed = {"pytest": _PYTEST_OPTIONS, "go": _GO_OPTIONS}.get(tool)
    if allowed is not None:
        return name in allowed
    never = _NEVER_OPTIONS.get(tool, ())
    return name not in never and not (len(name) > 2 and any(n.startswith(name) for n in never))


def _targets_check(tool: str, args: list[str]) -> bool:
    """Do nx or turbo run nothing but checks? The project names their targets, as in make."""
    words = _own_words(tool, args) or [""]
    if tool == "turbo":
        return all(map(_checks, words[1:] if len(words) > 1 and words[0] == "run" else words))
    if words[0] in ("run-many", "affected"):
        return len(words) > 1 and all(map(_checks, words[1:]))
    if words[0] == "run":  # project:target:configuration
        return len(words) == 2 and _checks("".join(words[1].split(":")[1:2]))
    return len(words) <= 2 and _checks(words[0])  # target project


def _coverage_checks(args: list[str]) -> bool:
    """``coverage run`` is asked for a test module, never for a script."""
    at = args.index("-m") if "-m" in args else 0
    tool = "".join(args[at + 1 : at + 2])
    return (
        at > 0
        and _own_words("coverage", args[1:at]) == []
        and tool in _PYTHON_TOOLS - {"coverage"}
        and _tool_checks(tool, args[at + 2 :])
    )


def _asked_to_check(tool: str, args: list[str]) -> bool:
    """Do the first words ask a tool that does more than check for a check?"""
    first = _FIRST_WORDS.get(tool)
    if first is not None and (not args or args[0] not in first):
        return False
    second = _SECOND_WORDS.get(" ".join([tool, *args[:1]]))
    return args[:1] != ["init"] and (second is None or "".join(args[1:2]) in second)


def _tool_checks(tool: str, args: list[str]) -> bool:
    """May a test or lint tool run with ``args``?"""
    if tool in ("nx", "turbo"):
        return _targets_check(tool, args)
    if tool == "cargo" and re.fullmatch(r"\+(?:nightly|stable|beta|[\d.]+)", "".join(args[:1])):
        args = args[1:]
    if not _asked_to_check(tool, args):
        return False
    if tool == "coverage" and args[0] == "run":
        return _coverage_checks(args)
    # More options: in a file, or inside the value of one.
    if any(arg[:1] == "@" or re.search(r"\baddopts\s*=\s*\S", arg) for arg in args):
        return False
    return all(_may_get(tool, arg) for arg in args if arg.startswith("-"))


def _all_check(runner: str, words: list[str]) -> bool:
    """Is each of these targets, tasks or sessions a check?"""
    if runner == "gradle":
        words = [_VARIANT.sub(r"\1", word) for word in words]
    # Maven fetches and starts any plugin that is named in full ("group:plugin:goal").
    full = runner == "mvn" and any(word.count(":") > 1 for word in words)
    return not full and all(map(_checks, words))


def _runner_checks(runner: str, args: list[str]) -> bool:
    """May a runner of project scripts, targets or sessions run with ``args``?"""
    if runner == "yarn" and args[:1] == ["workspace"]:
        args = args[2:]
    elif runner == "yarn" and args[:2] == ["workspaces", "run"]:
        args = args[1:]
    words = _own_words(runner, args)
    if words is None:
        return False
    if runner == "tox":
        return words in ([], ["run"], ["r"], ["run-parallel"], ["p"])
    if not words:
        return runner in ("make", "just", "rake", "nox")  # what the project does by default
    if runner in _ALL_NAMES:
        return _all_check(runner, words)
    if words[0] in _JS_TOOLS and runner in ("npx", "pnpm", "yarn", "bun"):
        return _tool_checks(words[0], args[args.index(words[0]) + 1 :])
    if words[0] in ("run", "run-script") and runner not in ("npx", "dotnet"):
        return len(words) > 1 and _checks(words[1])
    if runner == "npm":
        return words[0] in ("test", "t", "tst")
    return runner != "npx" and _checks(words[0])


def safe(command: str) -> bool:
    """May Folio run ``command`` by itself? A known runner that is asked for a check, no
    shell syntax. What it is asked for is read from lists of what is allowed."""
    command = command.strip()
    if not command or len(command) > 240 or _SHELL.search(command):
        return False
    argv = split(command)
    return not any(map(_OUTSIDE.search, argv[1:])) and _allowed(argv)


def _allowed(argv: list[str]) -> bool:
    if not argv:
        return False
    # A bare program name only: a path (also a Windows one on another system) is
    # somebody's own binary, not the runner the name stands for.
    if any(mark in argv[0] for mark in ("/", "\\", ":")):
        return False
    head = argv[0].lower().removesuffix(".exe").removesuffix(".cmd")
    if argv[:2] == ["uv", "run"]:
        command = _after_uv(argv)[1]
        if command[:1] and command[0] in _PYTHONS and command[1:2] == ["manage.py"]:
            return command[2:3] in (["test"], ["check"])  # Django's own runner
        # An inner "uv run" would start the interpreter of the project's .venv.
        return command[:1] != ["uv"] and _allowed(command)
    if head in _PYTHONS:
        # Only allow `-m <approved_test_or_lint_module> ...` so an untrusted
        # CHECK line cannot run arbitrary scripts or modules via `python`.
        if len(argv) < 3 or argv[1] != "-m" or argv[2] not in _PYTHON_TOOLS:
            return False
        return _tool_checks(argv[2], argv[3:])
    if head in _PYTHON_TOOLS or head in ("go", "cargo", "nx", "turbo"):
        return _tool_checks(head, argv[1:])
    return head in _NAMED and _runner_checks(head, argv[1:])


def _said(summary: str) -> list[str]:
    """The ``CHECK:`` commands of an agent's summary, in order."""
    lines = (" ".join(found[1].split()) for found in _CHECK_LINE.finditer(summary or ""))
    return list(dict.fromkeys(lines))


def harvest(summary: str) -> list[str]:
    """The ones that Folio may run."""
    return [command for command in _said(summary) if safe(command)][:MAX_HARVEST]


def _passed(detail: str) -> set[str]:
    return {found.group("command") for found in map(_PASSED.match, detail.splitlines()) if found}


def proved(summary: str, detail: str) -> list[str]:
    """The ``CHECK:`` commands of ``summary`` that passed on the change, read from the
    judge's ``detail``: the candidates a merge of this change keeps."""
    passed = _passed(detail)
    return [command for command in harvest(summary) if commands.shown(split(command)) in passed]


def tested(tests: list[list[str]], detail: str) -> bool:
    """Did the project's test command pass here, or any check at all where it has none?
    That is the whole proof of a change no CI looks at."""
    passed = _passed(detail)
    return all(commands.shown(argv) in passed for argv in tests) if tests else bool(passed)


def area(changed: list[str]) -> str:
    """The folder a change lives in: the deepest folder that holds all its files, ending
    in ``/``; ``""`` when only the project's root does (a file at the root, or files in
    two top-level folders). A folder whose name starts with a dot (``.storybook/``) is a
    folder like any other."""
    folders = [Path(path.replace("\\", "/")).parent.as_posix() for path in changed]
    if not folders:
        return ""
    # The parent of a file at the root is "."; ``commonpath`` leaves it out, so the root is "".
    # Only the slashes are stripped: a leading dot belongs to the folder's name.
    common = os.path.commonpath(folders).replace("\\", "/").strip("/")
    return f"{common}/" if common else ""


def applies(check: Check, changed: list[str]) -> bool:
    if not check.trigger:
        return True
    return any(path.replace("\\", "/").startswith(check.trigger) for path in changed)


def _python(worktree: Path) -> str:
    """Return the trusted host interpreter; never execute an agent-writable worktree venv."""
    _ = worktree
    return sys.executable


def _uv_python(uv: str, worktree: Path, folder: Path, version: str) -> str:
    """An interpreter the project in ``folder`` accepts, looked for outside of it: uv would
    start the one in its ``.venv``, or one its ``.python-version`` names by path."""
    wanted = [version] if version else []
    for name, stated in _PYTHON_WANTED.items():
        with contextlib.suppress(OSError, UnicodeDecodeError):  # no such file: any version will do
            wanted += stated.findall((folder / name).read_text(encoding="utf-8"))[:1]
    with tempfile.TemporaryDirectory() as empty:
        for version in (*wanted, ""):
            find = [uv, "python", "find", "--system", *([version] if version else [])]
            found = gitcmd.run(find, empty, timeout=60, env=judge._env(worktree))
            if found.ok and found.out.strip():
                return found.out.strip()
    return sys.executable


def resolve(argv: list[str], worktree: Path) -> list[str]:
    """``argv`` with its program made findable (venv Python, ``npm.cmd`` on Windows)."""
    if not argv:
        return argv
    head = argv[0]
    if Path(head).name.lower().removesuffix(".exe") in _PYTHONS:
        return [_python(worktree), *argv[1:]]
    if argv[:2] == ["uv", "run"] and (uv := shutil.which("uv", path=judge._env(worktree)["PATH"])):
        # A fresh environment from the lock file: the agent can write the project's .venv.
        options, command = _after_uv(argv)
        given = dict(options)
        folder = worktree / given.get("--directory", "") / given.get("--project", "")
        ours = ("--python", "--isolated", "--frozen", "--locked", "--no-sync")
        kept = [part for option in options if option[0] not in ours for part in option if part]
        locked = ["--frozen"] if (folder / "uv.lock").is_file() else []
        python = ["--python", _uv_python(uv, worktree, folder, given.get("--python", ""))]
        argv = [head, "run", "--isolated", *python, *locked, *kept, *command]
    if head.lower().removesuffix(".cmd") == "npx":
        # Only what the project has already. A "yes" after it would overrule that.
        tool = next((i for i, arg in enumerate(argv) if i and arg[:1] != "-"), len(argv))
        kept = [arg for arg in argv[1:tool] if arg not in ("-y", "--yes")]
        argv = [head, "--no-install", *kept, *argv[tool:]]
    if head == "mvn" and any(re.fullmatch(r"[\w-]+:[\w-]+", arg) for arg in argv[1:]):
        argv = [head, "--offline", *argv[1:]]  # "checkstyle:check": likewise
    found = shutil.which(head, path=judge._env(worktree).get("PATH"))
    return [found, *argv[1:]] if found else argv


def run_command(argv: list[str], worktree: Path, *, timeout: float) -> tuple[str, str]:
    """``("passed" | "failed" | "timeout", detail)`` for one command in ``worktree``."""
    started = time.monotonic()
    result = gitcmd.run(
        resolve(argv, worktree), worktree, timeout=timeout, env=judge._env(worktree)
    )
    took = int(time.monotonic() - started)
    shown = commands.shown(argv)
    if result.ok:
        return "passed", f"`{shown}` passed in {took} s"
    if result.code == 124:
        return "timeout", f"`{shown}` did not finish within {int(timeout / 60)} min"
    return "failed", f"`{shown}` failed after {took} s:\n{result.tail()}"


def _stored(
    store: FolioStore,
    project: str,
    root: Path,
    changed: list[str],
    lines: list[str],
    timeout: float,
) -> tuple[str, int]:
    """Run the project's active checks for this area: ``(failure, how many ran)``."""
    ran = 0
    for check in store.checks(project, states=("active",)):
        if not applies(check, changed) or not safe(check.command):
            continue
        verdict, detail = run_command(split(check.command), root, timeout=timeout)
        if verdict == "timeout":
            lines.append(detail)
            continue
        store.count_check(check.id, passed=verdict == "passed")
        if verdict == "failed":
            if check.fails + 1 - check.passes >= ARCHIVE_AFTER_FAILS:
                store.set_check_state(check.id, "archived")
            return "A check that proved earlier changes in this area fails now.\n" + detail, ran
        lines.append(detail)
        ran += 1
    return "", ran


def _named(
    store: FolioStore,
    project: str,
    run_id: str,
    root: Path,
    changed: list[str],
    summary: str,
    lines: list[str],
    timeout: float,
) -> tuple[str, int]:
    """Run the commands the agent named, and remember those that pass: ``(failure, ran)``."""
    ran = 0
    trigger = area(changed)
    for command in _said(summary):
        if not safe(command):
            lines.append(f"`{command[:120]}` was not run again: Dodaios runs known checks only")
    for command in harvest(summary):
        verdict, detail = run_command(split(command), root, timeout=timeout)
        if verdict == "failed":
            return "A check you named in your summary fails when run again.\n" + detail, ran
        lines.append(detail)
        if verdict == "passed":
            ran += 1
            store.note_check(project, command, trigger=trigger, origin=run_id, title=command[:80])
    return "", ran


def _suite(
    store: FolioStore,
    project: str,
    root: Path,
    tests: list[list[str]],
    setup: list[list[str]],
    lines: list[str],
    timeout: float,
) -> str:
    """Run the repository's own test command; the failure, or ``""``."""
    env = judge._env(root)
    for argv in setup:
        if judge._needs_setup(root, argv):
            done = gitcmd.run(resolve(argv, root), root, timeout=judge.SETUP_TIMEOUT_S, env=env)
            if not done.ok:
                return f"`{commands.shown(argv)}` failed:\n{done.tail()}"
    for argv in tests:
        verdict, detail = run_command(argv, root, timeout=timeout)
        if verdict == "failed":
            return "The repository's tests fail with your change.\n" + detail
        if verdict == "timeout":
            store.set_meta(f"slow_suite:{project}", "1")
        lines.append(detail)
    return ""


def judge_change(
    store: FolioStore,
    *,
    project: str,
    run_id: str,
    worktree: str | Path,
    changed: list[str],
    summary: str,
    tests: list[list[str]],
    setup: list[list[str]],
    ci_runs_suite: bool = False,
    suite_timeout_s: float = SUITE_TIMEOUT_S,
    check_timeout_s: float = CHECK_TIMEOUT_S,
) -> tuple[bool, str]:
    """``(passed, detail)``. Blocking: runs commands in ``worktree``.

    On a failure ``detail`` is what goes back to the coding agent; on a pass
    it is the list of what was run, for the pull request and the page.
    """
    root = Path(worktree)
    blocked = judge.guard(changed)
    if blocked:
        return False, (
            "The change touches files Dodaios never ships (CI, deployment, secrets, "
            "instruction files). Revert your changes to: " + ", ".join(blocked[:8])
        )
    lines: list[str] = []
    failure, stored = _stored(store, project, root, changed, lines, check_timeout_s)
    if failure:
        return False, failure
    failure, named = _named(store, project, run_id, root, changed, summary, lines, check_timeout_s)
    if failure:
        return False, failure
    if not tests:
        lines.append("This repository has no test command; no test suite was run.")
    elif ci_runs_suite and stored + named:
        lines.append("The full test command was left to CI; the checks above cover the change.")
    elif store.meta(f"slow_suite:{project}") == "1":
        by_ci = "CI runs it" if ci_runs_suite else "it was not run"
        lines.append(f"The full test command takes too long for a local run here; {by_ci}.")
    else:
        failure = _suite(store, project, root, tests, setup, lines, suite_timeout_s)
        if failure:
            return False, failure
    return True, "\n".join(lines)


def to_json(check: Check) -> dict[str, Any]:
    """The page's row: ``state`` is ``active`` (it judges every change of its folder),
    ``candidate`` (it judges nothing until a merged change passed it) or ``archived``."""
    return {
        "id": check.id,
        "project": check.project,
        "title": check.title or check.command,
        "command": check.command,
        "trigger": check.trigger,
        "passes": check.passes,
        "fails": check.fails,
        "state": check.state if check.state in ("active", "archived") else "candidate",
        "origin": check.origin,
    }
