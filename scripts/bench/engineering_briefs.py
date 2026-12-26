"""Reproduce the casual request, pre-change and candidate brief on synthetic data.

Run from a full clone. No accounts, providers or coding agents are contacted.
See tests/fixtures/engineering_briefs/method.md for the comparison protocol.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import statistics
import subprocess
import sys
import tempfile
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "engineering_briefs"
BASE = "7d3ddc8a26a80269d331e4d7812140d8b356eee1"
ARMS = ("A", "B", "C")
TRIALS = ("button-blue", "caption-clock", "retry-stock")
PROBES = ("keep", "reuse", "gaps", "proof", "avoid")
FILE = re.compile(
    r"(?<![\w./])((?:[\w.-]+/)*[\w-]+\.(?:py|vue|gd|tsx?|jsx?|svelte|sql|css|toml|json))\b"
)

sys.path.insert(0, str(ROOT))

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402


def fixtures(stem: str) -> Any:
    return yaml.safe_load((FIXTURES / f"{stem}.yaml").read_text(encoding="utf-8"))


def dump(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def baseline(work: Path) -> Path:
    """Extract only the fixed first-party Python and field data, without a checkout."""
    archive = work / "baseline.zip"
    subprocess.run(
        [
            "git",
            "archive",
            "--format=zip",
            "-0",
            f"--output={archive}",
            BASE,
            "dodaios/*.py",
            "dodaios/briefs/field_data",
        ],
        cwd=ROOT,
        check=True,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    source = work / "baseline"
    with zipfile.ZipFile(archive) as files:
        files.extractall(source)
    return source


def worker(
    work: Path, source: Path, arm: str, cases: list[dict[str, Any]], args: argparse.Namespace
) -> dict[str, Any]:
    folder = work / arm
    folder.mkdir()
    recording = {}
    path = None if args.route == "chat" and arm == "B" else args.replay
    if path and path.is_file():
        recording = json.loads(path.read_text(encoding="utf-8"))[arm]
    answers = {}
    if path:
        for case in cases:
            key = case["id"]
            if recording:
                answers[key] = recording[key]["rounds"]
            else:
                answer = path / arm / f"{key}.json"
                answers[key] = json.loads(answer.read_text(encoding="utf-8"))
            if not isinstance(answers[key], list):
                raise ValueError(f"{key} should contain an array of recorded responses")
    options = {
        "cases": [
            {k: c[k] for k in ("id", "project", "request", "answer") if k in c} for c in cases
        ],
        "source": str(source),
        "arm": arm,
        "projects": fixtures("projects"),
        "mode": args.mode,
        "route": args.route,
        "answers": answers,
        "repeats": args.repeats,
    }
    env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "WINDIR") if k in os.environ}
    env.update(
        HOME=str(folder),
        USERPROFILE=str(folder),
        PYTHONPATH=str(source),
        PYTHONNOUSERSITE="1",
        JARVIS_DATA_DIR=str(folder / "data"),
        GIT_CEILING_DIRECTORIES=str(folder),
    )
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            "-X",
            "utf8",
            str(Path(__file__).with_name("engineering_writer.py")),
        ],
        cwd=folder,
        env=env,
        input=json.dumps(options),
        stdout=subprocess.PIPE,
        check=True,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    results = json.loads(result.stdout)
    for key, row in results.items():
        if recording:
            observed = digest(row["requests"][-1]) if row["requests"] else ""
            row["matched_input"] = recording[key]["sha256"] == observed
        if args.capture and row["requests"]:
            # There was intentionally no final answer. Don't score a fallback as inference.
            row.update(status="captured", text="")
    return results


def digest(request: dict[str, Any]) -> str:
    snapshot = json.dumps(request, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(snapshot.encode("utf-8")).hexdigest()


def count_tokens(texts: list[str], node_root: Path | None) -> list[int]:
    """Optional exact tokenization of the text, never an estimate of provider charges."""
    if not node_root:
        return [math.ceil(len(t) / 4) for t in texts]
    code = """
    const {encode} = require("gpt-tokenizer/encoding/o200k_base");
    const texts = JSON.parse(require("fs").readFileSync(0, "utf8"));
    process.stdout.write(JSON.stringify(texts.map(s => encode(s).length)));
    """
    result = subprocess.run(
        ["node", "-e", code],
        cwd=node_root,
        input=json.dumps(texts),
        stdout=subprocess.PIPE,
        check=True,
        encoding="utf-8",
        creationflags=NO_WINDOW_CREATIONFLAGS,
    )
    return json.loads(result.stdout)


def payload(value: Any) -> str:
    """Consistent representation of text, message history and tool schemas across writers."""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def measure(rows: list[dict[str, Any]], node_root: Path | None) -> None:
    texts = []
    for row in rows:
        texts.append(row["text"])
        for request in row.get("requests", []):
            texts.append(payload({k: request[k] for k in ("system", "messages", "tools")}))
        texts.extend(payload(response) for response in row.get("responses", []))
    lengths = iter(count_tokens(texts, node_root))
    for row in rows:
        row["agent_tokens"] = next(lengths)
        row["writer_input_tokens"] = sum(next(lengths) for _ in row.get("requests", []))
        row["writer_output_tokens"] = sum(next(lengths) for _ in row.get("responses", []))


def offered_pairs(row: dict[str, Any]) -> list[dict[str, Any]]:
    """Inspect proposed advice separately from what survived validation."""
    proposals: list[dict[str, Any]] = []
    for response in row.get("responses", []):
        if isinstance(response, str):
            try:
                response = json.loads(response)
            except ValueError:
                continue  # Some recorded writers give plain text or malformed JSON.
        if isinstance(response, dict):
            body = response.get("input", response)
            if isinstance(body, dict) and isinstance(body.get("engineering"), list):
                proposals.extend(item for item in body["engineering"] if isinstance(item, dict))
    return proposals


def inspect_text(
    case: dict[str, Any], row: dict[str, Any], projects: dict[str, dict[str, str]]
) -> None:
    """These flags are for inspection. Mentions can include negations or false claims."""
    text = row["text"]
    pairs = offered_pairs(row)
    row["proposed_pairs"] = len(pairs)
    row["retained_pairs"] = sum(
        all(
            isinstance(pair.get(k), str) and pair[k] and pair[k] in text
            for k in ("approach", "check")
        )
        for pair in pairs
    )
    row["matches"] = {
        group: [p for p in case.get(group, []) if re.search(p, text, re.IGNORECASE)]
        for group in PROBES
    }
    row["missing"] = {
        group: [p for p in case.get(group, []) if p not in row["matches"][group]]
        for group in PROBES
        if group != "avoid"
    }
    known = projects.get(case.get("project", ""), {})
    row["unseen_files"] = sorted(set(FILE.findall(text)).difference(known))
    row["short_expanded"] = bool(
        case.get("short") and len(text) > max(280, 3 * len(case["request"]))
    )


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    times = sorted(ms for r in rows for ms in r.get("ms", []))
    delivered = [r for r in rows if r["text"]]
    total = sum(r["agent_tokens"] for r in delivered)
    hits = {k: sum(len(r["matches"][k]) for r in delivered) for k in PROBES}
    return {
        "status": dict(Counter(r["status"] for r in rows)),
        "delivered": len(delivered),
        "proposed_pairs": sum(r.get("proposed_pairs", 0) for r in rows),
        "retained_pairs": sum(r.get("retained_pairs", 0) for r in rows),
        "input_drift": sum(r.get("matched_input") is False for r in rows),
        "unchanged": sum(r["unchanged"] for r in delivered),
        "chars": sum(len(r["text"]) for r in delivered),
        "agent_tokens": total,
        "writer_input_tokens": sum(r["writer_input_tokens"] for r in rows),
        "writer_output_tokens": sum(r["writer_output_tokens"] for r in rows),
        "writer_calls": sum(len(r.get("requests", [])) for r in rows),
        "median_ms": round(statistics.median(times), 4) if times else None,
        "p95_ms": times[math.ceil(0.95 * len(times)) - 1] if times else None,
        "max_ms": times[-1] if times else None,
        "hits": hits,
        "misses": {k: sum(len(r["missing"][k]) for r in delivered) for k in PROBES if k != "avoid"},
        "gap_and_proof_hits_per_1000_tokens": (
            round(1000 * (hits["gaps"] + hits["proof"]) / total, 2) if total else None
        ),
        "short_expanded": sum(r["short_expanded"] for r in delivered),
        "unseen_files": sum(bool(r["unseen_files"]) for r in delivered),
    }


def trials(
    out: Path,
    rows: dict[str, Any],
    cases: list[dict[str, Any]],
    projects: dict[str, Any],
    seed: int,
) -> None:
    """Assign each agent one prompt per revision and each project once per revision."""
    rng = random.Random(seed)  # noqa: S311 - reproducible counterbalancing
    order, keys = list(ARMS), list(TRIALS)
    rng.shuffle(order)
    rng.shuffle(keys)
    assignment: dict[str, dict[str, str]] = {}
    for i, group in enumerate(("birch", "maple", "willow")):
        assignment[group] = {}
        for j, key in enumerate(keys):
            arm = order[(i + j) % len(order)]
            assignment[group][key] = arm
            case = next(c for c in cases if c["id"] == key)
            text = rows[key][arm]["text"]
            if not text:
                raise ValueError(f"No brief to give to a trial agent for {key} {arm}")
            folder = out / "trials" / group / case["project"]
            folder.mkdir(parents=True)
            for name, body in projects[case["project"]].items():
                (folder / name).write_text(body, encoding="utf-8")
            (folder / "request.txt").write_text(text, encoding="utf-8")
    dump(out / "assignment.json", assignment)


def coding_conditions(rows: dict[str, Any], baseline_report: Path | None) -> dict[str, Any]:
    """Only for coding trials. Preserve the same-route A/B/C metrics separately."""
    if baseline_report is None:
        return rows
    prior = json.loads(baseline_report.read_text(encoding="utf-8"))
    if prior.get("baseline") != BASE or prior.get("route") != "synthesis":
        raise ValueError("Coding baseline must be the pinned synthesis report")
    conditions = {}
    for key in TRIALS:
        case = rows[key]
        old = prior["cases"][key]
        if old["A"]["text"] != case["A"]["text"]:
            raise ValueError(f"Different user request for {key}")
        conditions[key] = {**case, "B": old["B"]}
    return conditions


def compare(args: argparse.Namespace, cases: list[dict[str, Any]]) -> dict[str, Any]:
    out = args.out
    projects = fixtures("projects")
    rows: dict[str, dict[str, dict[str, Any]]] = {
        c["id"]: {
            "A": {
                "text": "\n\n".join(filter(None, (c["request"], c.get("answer")))),
                "status": "original",
            }
        }
        for c in cases
    }
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp).resolve()
        for arm, source in (("B", baseline(work)), ("C", ROOT)):
            (out / arm).mkdir()
            results = worker(work, source, arm, cases, args)
            for key, row in results.items():
                rows[key][arm] = row
                if row["requests"]:
                    dump(out / arm / f"{key}.json", row["requests"][-1])
    measure([r for case in rows.values() for r in case.values()], args.o200k)
    for case in cases:
        for row in rows[case["id"]].values():
            inspect_text(case, row, projects)
            row["unchanged"] = row["text"] == rows[case["id"]]["A"]["text"]
            row["calls"] = len(row.get("requests", []))
    stats = {arm: summary([case[arm] for case in rows.values()]) for arm in ARMS}
    paired = [case for case in rows.values() if all(case[a]["text"] for a in ARMS)]
    matched = {arm: summary([case[arm] for case in paired]) for arm in ARMS}
    for case in rows.values():
        for row in case.values():
            row.pop("requests", None)
            row.pop("responses", None)
    if args.trials is not None:
        trials(out, coding_conditions(rows, args.trial_baseline), cases, projects, args.trials)
    report = {
        "baseline": BASE,
        "route": args.route,
        "mode": args.mode,
        "repeats": args.repeats,
        "provider_cost_usd": None,
        "token_unit": "o200k_base" if args.o200k else "ceil(characters / 4)",
        "stats": stats,
        "all_arms_delivered": matched,
        "followups": args.followups,
        "heldout": args.heldout,
        "trial_seed": args.trials,
        "trial_control": "synthesis" if args.trial_baseline else args.route,
        "cases": rows,
    }
    dump(out / "report.json", report)
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="New results folder")
    parser.add_argument("--case", action="append", help="Limit to this id, repeatable")
    parser.add_argument("--repeats", type=int, default=3, help="Local timing samples per case")
    parser.add_argument("--route", choices=("synthesis", "chat", "pane"), default="synthesis")
    parser.add_argument("--o200k", type=Path, help="Folder with gpt-tokenizer installed for Node")
    parser.add_argument("--followups", action="store_true", help="Include synthetic decisions")
    parser.add_argument("--heldout", action="store_true", help="Separate direct chat challenge")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--capture", action="store_true", help="Capture actual writer inputs")
    mode.add_argument(
        "--replay",
        nargs="?",
        const=FIXTURES / "recorded.json",
        type=Path,
        help="Replay the recorded fixture or a directory with B and C answers",
    )
    parser.add_argument("--trials", type=int, help="Create balanced coding trials with this seed")
    parser.add_argument("--trial-baseline", type=Path, help="Synthesis report for chat trial B")
    args = parser.parse_args()
    args.mode = "capture" if args.capture else "replay" if args.replay else "offline"
    if args.repeats < 1:
        parser.error("--repeats must be at least one")
    if args.replay == FIXTURES / "recorded.json":
        if args.followups:
            args.replay = FIXTURES / "resolved.json"
        elif args.route == "chat":
            args.replay = FIXTURES / ("heldout.json" if args.heldout else "chat.json")
    if args.mode != "offline" and args.route == "pane":
        parser.error("Use --route chat or --route synthesis for capture and replay")
    if args.followups and args.route != "synthesis":
        parser.error("Use --route synthesis for follow-up decisions")
    if args.heldout and args.route != "chat":
        parser.error("Use --route chat for the separate challenge")
    if args.trial_baseline and (args.trials is None or args.route != "chat"):
        parser.error("Use --trial-baseline with --route chat and --trials")
    corpus = fixtures("heldout" if args.heldout else "cases")
    cases = [c for c in corpus if not args.case or c["id"] in args.case]
    if args.followups:
        answered = fixtures("followups")
        cases = [dict(c, answer=answered[c["id"]]) for c in cases if c["id"] in answered]
    ids = {c["id"] for c in cases}
    if not ids or (args.case and set(args.case) != ids):
        parser.error("Unknown case id")
    if args.trials is not None and (not ids.issuperset(TRIALS) or args.capture):
        parser.error("Trials need all three trial cases and delivered briefs")
    args.out.mkdir(parents=True)
    stats = compare(args, cases)
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
