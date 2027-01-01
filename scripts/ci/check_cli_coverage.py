"""CLI coverage gate.

The Jarvis CLI's dynamic ``jarvis api ...`` layer turns every mounted REST route
into a command automatically, so "every WebUI action is a CLI command" holds as
long as every route module is actually mounted. This gate enforces exactly that:
every ``dodaios/ui/web/*_routes.py`` that defines a ``router = APIRouter(...)`` MUST
be imported (and thus mounted) by ``server.py``.

It enforces two things: (1) every router is mounted — catching the "route defined
but never ``include_router``'d" bug class (this happened with the frontier routes);
and (2) every ``APIRouter(...)`` declares ``tags=`` so its operations land in a
clean ``jarvis api <tag>`` group instead of the ``default`` bucket. Run from a
pre-push hook and in CI; also covered by ``tests/unit/cli_ctl/test_cli_coverage.py``.

Static analysis only — it never boots the app, so it is cheap and dependency-free.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _route_sources  # noqa: E402

_REPO = Path(__file__).resolve().parents[2]
_WEB = _REPO / "dodaios" / "ui" / "web"
_SERVER = _WEB / "server.py"
_SERVER_PARTS = _WEB / "server_parts"

# Route modules that are intentionally NOT mounted directly from server.py. Add a
# stem here only with a written reason; the gate stays fail-closed otherwise.
_ALLOWLIST: set[str] = {
    # Sub-router factory mounted by dodaios/ui/web/mobile_routes.py via
    # router.include_router(build_extended_router(require_device)), so it is
    # reachable everywhere mobile_routes is mounted (app_setup.py + lazy_routes.py).
    "mobile_extended_routes",
    # The native companion's pairing and grant routes (BL-010), mounted the same
    # way by mobile_routes.py via router.include_router(_native_router()).
    "native_routes",
}
# Intentionally empty: frontier_routes and self_mod_routes were the last two
# unmounted modules and are now include_router'd in server.py, so the gate fully
# covers every route module again. Add a stem here only with a written reason.

_ROUTER_DEF = re.compile(r"^\s*\w+\s*=\s*APIRouter\(", re.MULTILINE)


def route_modules() -> list[str]:
    """Stems of every route module or package under dodaios/ui/web that defines an APIRouter.

    A package counts when any of its modules does: the facade in ``__init__.py`` holds the
    router the server mounts, the sub-routers are included into it.
    """
    out: list[str] = []
    for stem, files in _route_sources.route_units(_WEB).items():
        if _route_sources.router_defs(files):
            out.append(stem)
    return sorted(out)


def unmounted_modules() -> list[str]:
    """Route module stems that server.py does not import (hence never mounts)."""
    server_src = _SERVER.read_text(encoding="utf-8")
    for part in sorted(_SERVER_PARTS.glob("*.py")):
        server_src += "\n" + part.read_text(encoding="utf-8")
    missing: list[str] = []
    for stem in route_modules():
        if stem in _ALLOWLIST:
            continue
        # server.py mounts a router by importing it: `from .<stem> import ...`.
        # The mounting code lives in server_parts/, one package level deeper.
        if f"from .{stem} import" not in server_src and f"from ..{stem} import" not in server_src:
            missing.append(stem)
    return missing


def _apirouter_arg_blocks(src: str) -> list[str]:
    """Return the argument text of every ``APIRouter(...)`` call in ``src``.

    Uses balanced-paren scanning so a multi-line constructor or a nested call
    (e.g. ``dependencies=[Depends(x)]``) is captured whole, not truncated at the
    first ``)``.
    """
    blocks: list[str] = []
    for m in re.finditer(r"APIRouter\(", src):
        i = m.end()
        depth = 1
        start = i
        while i < len(src) and depth > 0:
            ch = src[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            i += 1
        blocks.append(src[start : i - 1])
    return blocks


_INCLUDED = re.compile(r"include_router\(\s*(?:[\w.]*\.)?(\w+)\.router")


def _package_problems(stem: str) -> list[str]:
    """Why a route package may expose an untagged router, as ``file: reason`` lines.

    The facade in ``__init__.py`` is the router the server mounts and must be tagged. A
    sub-router without ``tags=`` is fine only when the facade includes it (it inherits the
    facade's tags); one that is mounted separately needs tags of its own.
    """
    folder = _WEB / stem
    files = _route_sources.route_units(_WEB)[stem]
    sources = {f: f.read_text(encoding="utf-8") for f in files}
    included = {name for text in sources.values() for name in _INCLUDED.findall(text)}
    init = folder / "__init__.py"
    facade_tagged = any(
        "tags=" in block for block in _apirouter_arg_blocks(sources.get(init, ""))
    )
    problems: list[str] = []
    for path, text in sources.items():
        blocks = _apirouter_arg_blocks(text)
        rel = path.relative_to(_WEB).as_posix()
        untagged = any("tags=" not in block for block in blocks)
        if path == init:
            if untagged:
                problems.append(f"{rel}: the facade's APIRouter(...) has no tags=[...]")
        elif untagged and not (path.stem in included and facade_tagged):
            reason = "is not included in a tagged facade router" if facade_tagged else (
                "has no tagged facade router in __init__.py"
            )
            problems.append(f"{rel}: an untagged APIRouter(...) {reason}")
    if not facade_tagged and not any(_apirouter_arg_blocks(t) for t in sources.values()):
        problems.append(f"{stem}/__init__.py: the package defines no APIRouter(...)")
    return problems


def untagged_details() -> list[str]:
    """``file: reason`` for every router that would land under ``default`` in ``jarvis api``."""
    out: list[str] = []
    for stem in route_modules():
        if stem in _ALLOWLIST:
            continue
        module = _WEB / f"{stem}.py"
        if module.is_file():
            text = module.read_text(encoding="utf-8")
            if any("tags=" not in block for block in _apirouter_arg_blocks(text)):
                out.append(f"{module.name}: an APIRouter(...) has no tags=[...]")
        else:
            out += _package_problems(stem)
    return out


def untagged_modules() -> list[str]:
    """Route module stems with >=1 ``APIRouter(...)`` that lacks ``tags=``.

    An untagged router is grouped under ``default`` in the dynamic
    ``jarvis api <tag> <op>`` tree, which breaks the gcloud-style command
    grouping. Every router must declare ``tags=["<domain>"]`` so its operations
    land in a clean ``jarvis api <tag>`` group.
    """
    names = {ln.split(":", 1)[0].split("/", 1)[0].removesuffix(".py") for ln in untagged_details()}
    bad = names
    return [stem for stem in route_modules() if stem in bad]


def main() -> int:
    status = 0
    missing = unmounted_modules()
    if missing:
        print("CLI coverage gate FAILED — route module(s) defined but not mounted:")
        for stem in missing:
            print(f"  - dodaios/ui/web/{stem}.py  (no `from .{stem} import` in server.py)")
        print(
            "\nA route that is not include_router'd is unreachable from the WebUI "
            "and the `jarvis` CLI. Mount it in dodaios/ui/web/server.py (or add it to "
            "the allowlist in scripts/ci/check_cli_coverage.py with a reason)."
        )
        status = 1
    untagged = untagged_modules()
    if untagged:
        print("CLI coverage gate FAILED — route module(s) with an untagged APIRouter:")
        for line in untagged_details():
            print(f"  - dodaios/ui/web/{line}")
        print(
            "\nAn untagged router is grouped under `default` in the dynamic "
            "`jarvis api <tag> <op>` tree, breaking gcloud-style grouping. Add "
            'tags=["<domain>"] to the APIRouter(...) call.'
        )
        status = 1
    if status == 0:
        print(
            f"CLI coverage gate OK — all {len(route_modules())} route modules are "
            "mounted and tagged."
        )
    return status


if __name__ == "__main__":
    sys.exit(main())
