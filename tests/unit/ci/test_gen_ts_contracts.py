"""Unit tests for scripts/ci/gen_ts_contracts.py (A1 Pydantic -> TS codegen)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "scripts" / "ci" / "gen_ts_contracts.py"


def _load_mod():
    spec = importlib.util.spec_from_file_location("gen_ts_contracts", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_render_model_interface_handles_literals_optionals_and_arrays() -> None:
    mod = _load_mod()

    class Sample(BaseModel):
        kind: Literal["ping", "pong"] = "ping"
        tags: list[str]
        note: str | None = None

    ts = mod.render_model_interface(Sample)
    assert "export interface Sample {" in ts
    assert 'kind?: "ping" | "pong";' in ts
    assert "tags: Array<string>;" in ts
    assert "note?: string | null;" in ts


def test_generated_contracts_file_is_in_sync() -> None:
    mod = _load_mod()
    out = REPO_ROOT / "dodaios" / "ui" / "web" / "frontend" / "src" / "schema" / "generated.ts"
    assert mod.main(["--check", "--out", str(out)]) == 0
