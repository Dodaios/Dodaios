#!/usr/bin/env python
"""Dodaios E2E QA runner for Live Calls (Google & OpenAI), Chat, and Dev WebView UI.

Usage:
    python scripts/dodaios_qa.py --list
    python scripts/dodaios_qa.py --mode fast --provider google,openai
    python scripts/dodaios_qa.py --mode live --provider google,openai --surface all
    python scripts/dodaios_qa.py --mode live --surface chat --filter draft
    python scripts/dodaios_qa.py --mode live --provider google --interval 60
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from dodaios.qa import load_scenarios, run_suite_sync  # noqa: E402

DEFAULT_SCENARIO_DIR = REPO / "tests" / "qa_scenarios"
ALL_PROVIDERS = ("google", "openai")


def _parse_providers(raw: str) -> list[str]:
    clean = raw.strip().lower()
    if not clean or clean == "all":
        return list(ALL_PROVIDERS)
    return [part.strip() for part in clean.split(",") if part.strip()]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--mode",
        choices=("fast", "live"),
        default="fast",
        help="fast = zero-quota invariant check; live = real Google/OpenAI + Dodaios Dev",
    )
    parser.add_argument(
        "--surface",
        choices=("all", "live", "chat", "ui"),
        default="all",
        help="filter scenarios by surface (default: all)",
    )
    parser.add_argument(
        "--provider",
        default="all",
        help="comma-separated providers: google, openai, or all (default: all)",
    )
    parser.add_argument(
        "--tag",
        action="append",
        default=[],
        help="filter scenarios by tag (repeatable)",
    )
    parser.add_argument(
        "--filter",
        default="",
        help="substring filter on scenario id or name",
    )
    parser.add_argument(
        "--file",
        default="",
        help="path to a single scenario YAML file or directory",
    )
    parser.add_argument(
        "--out",
        default="",
        help="output root directory for reports (default: logs/dodaios_qa)",
    )
    parser.add_argument(
        "--cdp-port",
        type=int,
        default=None,
        help="override Dodaios Dev WebView CDP port",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=0.0,
        help="repeat QA runs every N minutes (0 = single run)",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="list matching scenarios and exit without running",
    )
    return parser


def _print_list(scenarios: list[object]) -> None:
    for sc in scenarios:
        provs = ",".join(getattr(sc, "providers", ()))
        tags = ",".join(getattr(sc, "tags", ()))
        print(
            f"{getattr(sc, 'id', ''):32s} | {getattr(sc, 'surface', ''):4s} "
            f"| {provs:14s} | {tags}"
        )


def _run_once(args: argparse.Namespace, scenarios: list[object], providers: list[str]) -> int:
    out_root = Path(args.out) if args.out else None
    report, paths = run_suite_sync(
        scenarios,  # type: ignore[arg-type]
        repo_root=REPO,
        mode=args.mode,
        providers=providers,
        out_root=out_root,
        cdp_port=args.cdp_port,
    )
    s = report.summary()
    print(
        f"[dodaios-qa] run={report.run_id} mode={report.mode} "
        f"pass={s['passed']} fail={s['failed']} skip={s['skipped']} "
        f"p50={s['p50_ms']}ms p95={s['p95_ms']}ms"
    )
    print(f"  markdown : {paths['markdown']}")
    print(f"  html     : {paths['html']}")
    print(f"  json     : {paths['json']}")
    return 1 if s["failed"] > 0 else 0


def main(argv: list[str] | None = None) -> int:
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except OSError as exc:
            print(f"(console encoding left as-is: {exc})", file=sys.stderr)
    args = _build_parser().parse_args(argv)
    providers = _parse_providers(args.provider)
    source = Path(args.file) if args.file else DEFAULT_SCENARIO_DIR
    scenarios = load_scenarios(
        source,
        surface=args.surface,
        providers=providers,
        tags=args.tag,
        name_filter=args.filter,
    )
    if args.list:
        _print_list(scenarios)
        return 0
    if not scenarios:
        print("No matching scenarios found.", file=sys.stderr)
        return 2
    if args.interval <= 0:
        return _run_once(args, scenarios, providers)

    while True:
        _run_once(args, scenarios, providers)
        time.sleep(max(1.0, args.interval * 60.0))


if __name__ == "__main__":
    raise SystemExit(main())
