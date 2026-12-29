"""Generate TypeScript wire-contract interfaces from Python Pydantic models.

Inspired by pingdotgg/t3code's single-source-of-truth contract package
(``packages/contracts``), adapted to Dodaios's Python/Pydantic + TypeScript
stack so backend models and frontend types cannot silently drift.

Usage:
    python scripts/ci/gen_ts_contracts.py          # regenerate generated.ts
    python scripts/ci/gen_ts_contracts.py --check  # exit 1 if out of date
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = REPO_ROOT / "dodaios" / "ui" / "web" / "frontend" / "src" / "schema" / "generated.ts"


def _ts_type(schema: dict[str, Any], defs: dict[str, Any]) -> str:
    """Convert a Pydantic JSON Schema node into a TypeScript type expression."""
    if "$ref" in schema:
        ref = str(schema["$ref"])
        return ref.rsplit("/", 1)[-1]
    if "const" in schema:
        return json.dumps(schema["const"])
    if "enum" in schema:
        # Sorted: ``typing`` caches ``Literal["a", "b"] | None`` by value, so the order is
        # that of whichever module was imported first.
        return " | ".join(sorted(json.dumps(v) for v in schema["enum"]))
    if "anyOf" in schema:
        parts = [_ts_type(sub, defs) for sub in schema["anyOf"]]
        deduped = list(dict.fromkeys(parts))
        return " | ".join(deduped)
    if "oneOf" in schema:
        parts = [_ts_type(sub, defs) for sub in schema["oneOf"]]
        deduped = list(dict.fromkeys(parts))
        return " | ".join(deduped)

    kind = schema.get("type")
    if kind == "string":
        return "string"
    if kind in ("integer", "number"):
        return "number"
    if kind == "boolean":
        return "boolean"
    if kind == "null":
        return "null"
    if kind == "array":
        items = schema.get("items")
        inner = _ts_type(items, defs) if isinstance(items, dict) else "unknown"
        return f"Array<{inner}>"
    if kind == "object":
        props = schema.get("properties")
        if isinstance(props, dict) and props:
            required = set(schema.get("required") or [])
            fields = []
            for key, prop_schema in props.items():
                opt = "" if key in required else "?"
                fields.append(f"{json.dumps(key)}{opt}: {_ts_type(prop_schema, defs)}")
            return "{ " + "; ".join(fields) + " }"
        additional = schema.get("additionalProperties")
        if isinstance(additional, dict):
            return f"Record<string, {_ts_type(additional, defs)}>"
        return "Record<string, unknown>"
    return "unknown"


def render_model_interface(model: type[BaseModel], *, export_name: str | None = None) -> str:
    """Render one Pydantic BaseModel class as a TypeScript ``export interface``."""
    schema = model.model_json_schema()
    defs = schema.get("$defs") if isinstance(schema.get("$defs"), dict) else {}
    name = export_name or model.__name__
    props = schema.get("properties") or {}
    required = set(schema.get("required") or [])

    lines: list[str] = []
    if defs:
        for def_name in sorted(defs):
            def_schema = defs[def_name]
            if isinstance(def_schema, dict) and def_schema.get("type") == "object":
                lines.append(_render_object_interface(def_name, def_schema, defs))
                lines.append("")

    lines.append(
        _render_object_interface(
            name, {"properties": props, "required": list(required)}, defs
        )
    )
    return "\n".join(lines)


def _render_object_interface(name: str, obj_schema: dict[str, Any], defs: dict[str, Any]) -> str:
    props = obj_schema.get("properties") or {}
    required = set(obj_schema.get("required") or [])
    body = [f"export interface {name} {{"]
    for key, prop_schema in props.items():
        if not isinstance(prop_schema, dict):
            continue
        opt = "" if key in required else "?"
        ts = _ts_type(prop_schema, defs)
        ident = key if key.isidentifier() else json.dumps(key)
        body.append(f"  {ident}{opt}: {ts};")
    body.append("}")
    return "\n".join(body)


def collect_contract_models() -> list[tuple[str, type[BaseModel]]]:
    """Return the canonical Pydantic wire models exported to TypeScript."""
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from dodaios.channels import ws_schema
    from dodaios.ui.web import ui_command_routes
    from dodaios.ui.web.agent_chat_routes import groups

    return [
        ("WSEventEnvelopeContract", ws_schema.WSEventEnvelope),
        ("WSWelcomeContract", ws_schema.WSWelcome),
        ("WSAudioLevelContract", ws_schema.WSAudioLevel),
        ("WSMessageInContract", ws_schema.WSMessageIn),
        ("WSCommandContract", ws_schema.WSCommand),
        ("UiOpenContract", ui_command_routes.UiOpenBody),
        ("UiLayoutContract", ui_command_routes.UiLayoutBody),
        ("CreateThreadGroupContract", groups.CreateThreadGroupBody),
    ]


def generate_ts_source(models: list[tuple[str, type[BaseModel]]] | None = None) -> str:
    """Build the full deterministic TypeScript contract file content."""
    target_models = models if models is not None else collect_contract_models()
    header = [
        "// AUTO-GENERATED by scripts/ci/gen_ts_contracts.py — DO NOT EDIT BY HAND.",
        "// Regenerate with: python scripts/ci/gen_ts_contracts.py",
        "",
    ]
    blocks = [render_model_interface(cls, export_name=name) for name, cls in target_models]
    return "\n".join(header) + "\n\n".join(blocks) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate TypeScript contracts from Pydantic models."
    )
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Output .ts file path")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify the output file is up to date without modifying it.",
    )
    args = parser.parse_args(argv)

    rendered = generate_ts_source()
    if args.check:
        if not args.out.is_file():
            print(f"Missing generated contracts file: {args.out}", file=sys.stderr)
            return 1
        current = args.out.read_text(encoding="utf-8")
        if current != rendered:
            print(
                f"Generated TypeScript contracts out of date: {args.out}\n"
                "Run: python scripts/ci/gen_ts_contracts.py",
                file=sys.stderr,
            )
            return 1
        print(f"OK: {args.out} is up to date.")
        return 0

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(rendered, encoding="utf-8", newline="\n")
    print(f"Wrote {args.out} ({len(rendered)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
