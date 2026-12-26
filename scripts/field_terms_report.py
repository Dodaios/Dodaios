"""Before and after the field-of-work terms, case by case, for people to read.

For every case in ``tests/fixtures/field_terms/*.yaml`` (or the files given on
the command line) this prints what the person said ("before"), the fields
Dodaios reads in it with their scores, and the lines a coding agent receives
in addition to its brief ("after", ``Reading.block()``). A summary follows:
how often the expected field came out on top, how many expected terms were
found, how many requests that belong to no field stayed without a reading, and
the same per field.

Usage:
    python scripts/field_terms_report.py [FILE.yaml ...] [--json] [--only-failures]

Nothing here calls a model or a provider: the reading is the lexicon's alone.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import yaml  # noqa: E402  (after the repo root is on the path, like the module below)

from dodaios.briefs import field_terms  # noqa: E402

CASES_DIR = REPO / "tests" / "fixtures" / "field_terms"


@dataclass
class Outcome:
    """One case and what the reading made of it."""

    file: str
    id: str
    said: str
    expected_field: str | None
    expected_terms: list[str]
    read_fields: list[dict[str, Any]]
    read_terms: list[dict[str, str]]
    block: str
    missing_terms: list[str] = field(default_factory=list)
    forbidden_terms: list[str] = field(default_factory=list)

    @property
    def top(self) -> str | None:
        return self.read_fields[0]["key"] if self.read_fields else None

    @property
    def field_ok(self) -> bool:
        if self.expected_field is None:
            return not self.read_fields
        return self.top == self.expected_field

    @property
    def passed(self) -> bool:
        return self.field_ok and not self.missing_terms and not self.forbidden_terms

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "top_field": self.top, "field_ok": self.field_ok,
                "passed": self.passed}


def load_cases(paths: Sequence[Path]) -> list[tuple[str, dict[str, Any]]]:
    """Every case of the files, with the name of the file it stands in."""
    found: list[tuple[str, dict[str, Any]]] = []
    for path in paths:
        rows = yaml.safe_load(path.read_text(encoding="utf-8")) or []
        if not isinstance(rows, list):
            raise ValueError(f"{path}: expected a list of cases")
        found += [(path.stem, row) for row in rows if isinstance(row, dict)]
    return found


def evaluate(file: str, case: dict[str, Any]) -> Outcome:
    said = str(case.get("said") or "")
    reading = field_terms.read(said)
    read_terms = [hit.term for hit in reading.terms]
    expected_field = case.get("field")
    expected_terms = [str(t) for t in case.get("terms") or []] if expected_field else []
    return Outcome(
        file=file,
        id=str(case.get("id") or "?"),
        said=said,
        expected_field=str(expected_field) if expected_field else None,
        expected_terms=expected_terms,
        read_fields=[{"key": f.key, "title": f.title, "score": f.score} for f in reading.fields],
        read_terms=[{"said": hit.said, "term": hit.term} for hit in reading.terms],
        block=reading.block(),
        missing_terms=[t for t in expected_terms if t not in read_terms],
        forbidden_terms=[t for t in case.get("not_terms") or [] if t in read_terms],
    )


def _ratio(part: int, whole: int) -> str:
    return f"{part}/{whole} ({100 * part / whole:.0f}%)" if whole else "0/0 (-)"


def summarize(outcomes: Sequence[Outcome]) -> dict[str, Any]:
    """The numbers over all cases, and the same per expected field."""
    positive = [o for o in outcomes if o.expected_field is not None]
    negative = [o for o in outcomes if o.expected_field is None]
    per_field: dict[str, dict[str, int]] = {}
    for outcome in positive:
        row = per_field.setdefault(
            str(outcome.expected_field),
            {"cases": 0, "field_ok": 0, "terms_expected": 0, "terms_found": 0},
        )
        row["cases"] += 1
        row["field_ok"] += int(outcome.field_ok)
        row["terms_expected"] += len(outcome.expected_terms)
        row["terms_found"] += len(outcome.expected_terms) - len(outcome.missing_terms)
    return {
        "cases": len(outcomes),
        "passed": sum(o.passed for o in outcomes),
        "field_cases": len(positive),
        "field_ok": sum(o.field_ok for o in positive),
        "terms_expected": sum(row["terms_expected"] for row in per_field.values()),
        "terms_found": sum(row["terms_found"] for row in per_field.values()),
        "negative_cases": len(negative),
        "negatives_held": sum(o.field_ok for o in negative),
        "forbidden_terms_read": sum(len(o.forbidden_terms) for o in outcomes),
        "per_field": dict(sorted(per_field.items())),
    }


def _verdict(outcome: Outcome) -> str:
    if outcome.passed:
        return "ok"
    problems = []
    if not outcome.field_ok:
        problems.append(f"expected field {outcome.expected_field}, read {outcome.top}")
    if outcome.missing_terms:
        problems.append(f"missing {outcome.missing_terms}")
    if outcome.forbidden_terms:
        problems.append(f"must not read {outcome.forbidden_terms}")
    return "FAIL: " + "; ".join(problems)


def render_case(outcome: Outcome) -> str:
    fields = ", ".join(f"{f['key']} ({f['score']})" for f in outcome.read_fields) or "none"
    expected = outcome.expected_field or "none"
    lines = [
        f"=== {outcome.file}:{outcome.id}  [{_verdict(outcome)}]",
        f"before: {outcome.said}",
        f"fields: {fields}   expected: {expected}",
    ]
    if outcome.expected_terms:
        lines.append(f"expected terms: {', '.join(outcome.expected_terms)}")
    lines.append("after:")
    if outcome.block:
        lines += [f"    {line}" for line in outcome.block.splitlines()]
    else:
        lines.append("    (nothing added to the brief)")
    return "\n".join(lines)


def render_summary(summary: dict[str, Any]) -> str:
    lines = [
        "=== Summary",
        f"cases:           {summary['cases']} ({summary['passed']} pass every check)",
        f"field accuracy:  {_ratio(summary['field_ok'], summary['field_cases'])}",
        f"term recall:     {_ratio(summary['terms_found'], summary['terms_expected'])}",
        f"negatives held:  {_ratio(summary['negatives_held'], summary['negative_cases'])}",
        f"forbidden terms read: {summary['forbidden_terms_read']}",
        "",
        f"{'field':<28} {'cases':>5}  {'field right':>13}  {'term recall':>13}",
    ]
    for key, row in summary["per_field"].items():
        right = _ratio(row["field_ok"], row["cases"])
        recall = _ratio(row["terms_found"], row["terms_expected"])
        lines.append(f"{key:<28} {row['cases']:>5}  {right:>13}  {recall:>13}")
    return "\n".join(lines)


def _utf8_output() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="*", type=Path, help="case files (default: all)")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    parser.add_argument("--only-failures", action="store_true", help="list failing cases only")
    args = parser.parse_args(argv)
    _utf8_output()
    paths = list(args.files) or sorted(CASES_DIR.glob("*.yaml"))
    if not paths:
        print(f"No case files found in {CASES_DIR}.", file=sys.stderr)
        return 2
    outcomes = [evaluate(file, case) for file, case in load_cases(paths)]
    shown = [o for o in outcomes if not (args.only_failures and o.passed)]
    summary = summarize(outcomes)
    if args.json:
        payload = {"cases": [o.as_dict() for o in shown], "summary": summary}
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0
    for outcome in shown:
        print(render_case(outcome) + "\n")
    print(render_summary(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
