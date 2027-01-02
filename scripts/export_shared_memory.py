#!/usr/bin/env python3
"""Export the personal memory vault to the shared agent-memory INBOX.

SDD-AGENT-MEMORY-002 WS1. Runs unattended (Task Scheduler) or on demand:

    python scripts/export_shared_memory.py [--data-dir DIR] [--export-dir DIR]
        [--memory-ps1 PATH] [--dry-run]

Defaults target the main checkout's ``data/`` directory and the installed
SharedAgentMemory runtime. Exit codes mirror ``memory.ps1``: 0 when every
document is persisted or unchanged, 2 when anything is pending or degraded,
1 on a fatal error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from dodaios.memory.vault import shared_export  # noqa: E402

_DEFAULT_MEMORY_PS1 = (
    Path.home()
    / "Documents"
    / "Codex"
    / "SharedAgentMemory"
    / "Runtime"
    / "memory.ps1"
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=_REPO_ROOT / "data",
        help="Dodaios data dir holding memory/vault.db (default: <repo>/data)",
    )
    parser.add_argument(
        "--export-dir",
        type=Path,
        default=None,
        help="Materialized export dir (default: <data-dir>/.memory-export)",
    )
    parser.add_argument(
        "--memory-ps1",
        type=Path,
        default=_DEFAULT_MEMORY_PS1,
        help="Path to the installed memory.ps1",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Render documents and report without calling memory.ps1",
    )
    args = parser.parse_args(argv)

    export_dir = args.export_dir or (args.data_dir / ".memory-export")
    report = shared_export.export(
        data_dir=args.data_dir,
        export_dir=export_dir,
        memory_ps1=args.memory_ps1,
        dry_run=args.dry_run,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report.get("status") == "error":
        return 1
    return 0 if report.get("status") == "ok" else 2


if __name__ == "__main__":
    raise SystemExit(main())
