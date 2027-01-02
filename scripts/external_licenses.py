"""Sync registry notices or verify the reviewed snapshot offline (Python 3.11+)."""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.packaging import bundle_inventory  # noqa: E402
from scripts.packaging import license_archives as archives  # noqa: E402
from scripts.packaging.license_inventory import canonical, digest, discover, tracked  # noqa: E402

DIRECTORY = ROOT / "external-licenses"
SEPARATOR = "\n======== SHA256 "
INDEX = "inventory.json"
NOTICES = "THIRD_PARTY_NOTICES.txt"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


@lru_cache(maxsize=2048)
def embedded_terms(body: str) -> bool:
    return bool(
        re.search(
            r"(?im)^\s*(GNU (?:AFFERO |LESSER )?GENERAL PUBLIC LICENSE"
            r"|SERVER SIDE PUBLIC LICENSE)\s*$"
            r"|\b(?:AGPL|SSPL)[-v ]\d|\bCC[- ]BY[- ]NC[ -]|\bnon[- ]?commercial use only\b",
            body,
        )
    )


def review(record: dict, config: dict, texts: dict) -> list[str]:
    reasons = []
    label = record["license"]
    if label == "UNKNOWN":
        label = record.get("identified", label)
    if label not in config["standard"]:
        reasons.append(f"Review terms: {label}")
    if not any(
        len(texts[h]) >= 300 and not re.search("authors|notice|copyright", Path(f).name, re.I)
        for f, h in record["documents"].items()
    ):
        reasons.append("Missing full license evidence")
    if any(embedded_terms(texts[h]) for h in record["documents"].values()):
        reasons.append("Check embedded copyleft or use restrictions, exceptions and alternatives")
    if record.get("risk"):
        reasons.append(record["risk"])
    return reasons


def check_reviews(packages: dict, config: dict, texts: dict) -> dict:
    holds = {}
    for key, record in packages.items():
        reasons = review(record, config, texts)
        if reasons:
            holds[key] = {"declared": record["license"], "reasons": reasons}
    return holds


def compare(expected: dict, actual: dict, label: str) -> None:
    if expected != actual:
        changed = sorted(
            k for k in expected.keys() | actual.keys() if expected.get(k) != actual.get(k)
        )
        raise ValueError(f"{label} changed: {', '.join(changed[:20])}. Review and sync.")


def add_documents(record: dict, documents: dict, texts: dict) -> None:
    for source, body in documents.items():
        if not body.strip() or SEPARATOR in body:
            raise ValueError(f"Bad document: {source}")
        body = re.sub(r"[ \t]+$", "", body, flags=re.M).strip() + "\n"
        # Upstream Markdown headings can look like unresolved Git conflict markers.
        body = re.sub(r"^=======$", " =======", body.expandtabs(), flags=re.M)
        h = digest(body)
        texts[h] = body
        record["documents"][source] = h


def supplements(packages: dict, config: dict, texts: dict) -> None:
    vite = json.loads(read(ROOT / "third_party/frontend-notice-sources.json"))
    for key, record in packages.items():
        if key.startswith("npm:"):
            name, version = key[4:].rsplit("@", 1)
            entries = vite["packages"]
            group = entries.get(key[4:], entries.get(name, {}))
            if group.get("version") == version:
                for doc in group["documents"]:
                    body = read(ROOT / doc["file"])
                    if digest(body) != doc["sha256"]:
                        raise ValueError(f"Changed upstream document: {doc['file']}")
                    add_documents(record, {doc["source"]: body}, texts)
        if key in config["identify"]:
            if record["license"] != "UNKNOWN":
                raise ValueError(f"Revisit manual identification for {key}")
            record["identified"] = config["identify"][key]
        if key in config["risks"]:
            record["risk"] = config["risks"][key]
    for key, credit in config["credits"].items():
        record = packages[key]
        template = DIRECTORY / "sources" / (record["license"] + "-terms.txt")
        add_documents(
            record,
            {"Standard terms and package author credit": credit + "\n\n" + read(template)},
            texts,
        )
    for entry in config["supplements"]:
        matches = [k for k in packages if any(fnmatch.fnmatchcase(k, p) for p in entry["packages"])]
        if not matches:
            raise ValueError(f"Obsolete supplement: {entry}")
        if "from" in entry:
            docs = {
                entry["from"] + "/" + f: texts[h]
                for f, h in packages[entry["from"]]["documents"].items()
            }
        else:
            docs = {entry["source"]: read(ROOT / entry["file"])}
        for key in matches:
            add_documents(packages[key], docs, texts)


def sync(packages: dict, constraints: dict, config: dict, cache: Path) -> dict:
    cache.mkdir(parents=True, exist_ok=True)
    texts: dict = {}

    def fetch(key: str) -> dict:
        record = packages[key]
        if key.startswith("pypi:"):
            name, version = key[5:].split("@")
            record.update(archives.pypi(cache, name, version, constraints.get(key)))
        return archives.collect(cache, record)

    with ThreadPoolExecutor(max_workers=6) as pool:
        for record, docs in zip(packages.values(), pool.map(fetch, packages), strict=True):
            record["documents"] = {}
            add_documents(record, docs, texts)
    supplements(packages, config, texts)
    return texts


def render(packages: dict, texts: dict, config: dict) -> str:
    owners: dict[str, list[str]] = {}
    for key, record in sorted(packages.items()):
        for h in set(record["documents"].values()):
            owners.setdefault(h, []).append(key)
    lines = [
        "Dodaios external licenses",
        "",
        "Includes build tools, optional and platform-specific packages. Inclusion does not",
        "mean a component ships or is cleared for redistribution. See inventory.json for",
        "archive sources, paths and review flags. See also NOTICE, third_party/, the web",
        "bundle notices and the frozen distribution's licenses/components.json.",
        "",
        *config["notices"],
        "",
    ]
    for path, description in sorted(config["documents"].items()):
        body = re.sub(r"[ \t]+$", "", read(ROOT / path), flags=re.M)
        lines.extend([description, path, "", body.strip(), ""])
    lines.append("Package records SHA256 " + digest(encode(packages)))
    body = "\n".join(lines)
    for h in sorted(owners):
        body += SEPARATOR + h + "\n" + "\n".join(owners[h]) + "\n--------\n" + texts[h]
    return body


def parse_texts(notices: str) -> dict:
    texts = {}
    for section in notices.split(SEPARATOR)[1:]:
        h, rest = section.split("\n", 1)
        body = rest.split("\n--------\n", 1)[1]
        if digest(body) != h:
            raise ValueError(f"Notice text changed: {h}")
        texts[h] = body
    return texts


def verify(packages: dict, constraints: dict, index: dict, config: dict, inputs: dict) -> dict:
    compare(index["inputs"], inputs, "Asset, notice or manifest")
    compare(dict.fromkeys(index["packages"], True), dict.fromkeys(packages, True), "Package set")
    texts = parse_texts(read(DIRECTORY / NOTICES))
    for key, original in packages.items():
        saved = index["packages"][key]
        compare(original, {k: saved.get(k) for k in original}, key)
        if key in constraints and saved["sha256"] not in constraints[key]:
            raise ValueError(f"Archive not in lock: {key}")
        if saved.get("identified") != config["identify"].get(key) or saved.get("risk") != config[
            "risks"
        ].get(key):
            raise ValueError(f"Stale policy for {key}")
        for h in saved["documents"].values():
            if h not in texts:
                raise ValueError(f"Missing document for {key}: {h}")
    packages.update(index["packages"])
    return texts


def inspect_installed(packages: dict, path: str) -> None:
    installed = metadata.distributions(path=[path]) if path else metadata.distributions()
    for dist in sorted(installed, key=lambda d: canonical(d.name)):
        key = f"pypi:{canonical(dist.name)}@{dist.version}"
        fields = dist.metadata
        terms = next(
            (fields[k] for k in ("License-Expression", "License") if k in fields), "UNKNOWN"
        )
        files = [
            str(f)
            for f in dist.files or []
            if archives.legal(str(f)) and Path(str(dist.locate_file(f))).is_file()
        ]
        print(
            json.dumps(
                {
                    "package": key,
                    "in_inventory": key in packages,
                    "declared": terms.splitlines()[0][:200],
                    "files": files,
                }
            )
        )


def run(args: argparse.Namespace) -> int:
    config = json.loads(read(DIRECTORY / "config.json"))
    paths = tracked(ROOT)
    packages, constraints, inputs = discover(ROOT, config, paths)
    bundle_inventory.verify(ROOT, paths, packages)
    inputs["external-licenses/config.json"] = digest(encode(config))
    for path in (DIRECTORY / "sources").glob("*.txt"):
        inputs[path.relative_to(ROOT).as_posix()] = digest(read(path))
    if args.installed is not None:
        inspect_installed(packages, args.installed)
        return 0
    if args.sync:
        with tempfile.TemporaryDirectory() as temp:
            texts = sync(packages, constraints, config, args.cache or Path(temp))
    else:
        index = json.loads(read(DIRECTORY / INDEX))
        texts = verify(packages, constraints, index, config, inputs)
    holds = check_reviews(packages, config, texts)
    for group in ("identify", "risks", "credits"):
        unused = set(config[group]) - packages.keys()
        if unused:
            raise ValueError(f"Stale {group}: {sorted(unused)}")
    output = {
        INDEX: encode(
            {
                "inputs": inputs,
                "packages": packages,
                "review": holds,
                "manual_review": config["open"],
            }
        ),
        NOTICES: render(packages, texts, config),
    }
    for name, body in output.items():
        path = DIRECTORY / name
        if args.sync:
            path.write_text(body, encoding="utf-8", newline="\n")
        elif read(path) != body:
            raise ValueError(f"Stale {name}. Review and sync.")
    print(
        f"{len(packages)} package versions, {len(texts)} distinct texts, "
        f"{len(holds)} package reviews, {len(config['open'])} manual reviews."
    )
    compare(config["review"], holds, "Unreviewed or obsolete findings (see inventory.json)")
    if args.strict and (holds or config["open"]):
        print("Unresolved distribution reviews. See inventory.json and config.json.")
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--sync", action="store_true", help="Download and regenerate")
    mode.add_argument("--check", action="store_true", help="Check offline (default)")
    mode.add_argument(
        "--installed", nargs="?", const="", help="Report active or supplied site-packages"
    )
    parser.add_argument("--cache", type=Path, help="Reuse a private archive cache during sync")
    parser.add_argument("--strict", action="store_true", help="Fail on outstanding reviews too")
    try:
        return run(parser.parse_args())
    except (ValueError, KeyError, OSError) as exc:
        print(f"External licenses: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
