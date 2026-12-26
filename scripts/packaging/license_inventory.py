"""Discover package identities, scopes and integrity constraints across release inputs."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tomllib
from pathlib import Path

from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS
from scripts.packaging.bundle_inventory import DIST

ASSETS = set(
    "woff woff2 otf ttf eot svg png webp jpg jpeg ico icns glb gltf bin r16 bloom gif "
    "mp4 wav mp3 ogg flac webm onnx npz tflite gguf safetensors wasm dll dylib so pyd exe "
    "zip tar gz whl rar 7z jar pdf".split()
)


def canonical(name: str) -> str:
    return re.sub("[-_.]+", "-", name.lower())


def digest(data: str) -> str:
    return hashlib.sha256(data.encode("utf8")).hexdigest()


def tracked(root: Path) -> list[str]:
    return sorted(
        subprocess.check_output(
            ["git", "ls-files", "-z"],
            cwd=root,
            encoding="utf-8",
            creationflags=NO_WINDOW_CREATIONFLAGS,
        )
        .strip("\0")
        .split("\0")
    )


def requirements(text: str) -> list[tuple[str, str, set[str] | None]]:
    pins = []
    for line in re.sub(r"\\\s*\n", " ", text).splitlines():
        if match := re.match(r"^([\w.-]+)==([^\s;\\]+)", line):
            hashes = set(re.findall(r"sha256:([a-f0-9]{64})", line))
            pins.append((canonical(match[1]), match[2], hashes or None))
    return pins


def python_inputs(path: str, text: str, declarations: dict) -> list[tuple]:
    if path.endswith("pyproject.toml"):
        doc = tomllib.loads(text)
        project = doc["project"]
        groups = {
            "base": project.get("dependencies", []),
            "build": doc.get("build-system", {}).get("requires", []),
            **project.get("optional-dependencies", {}),
        }
        declarations[path] = {"license": project.get("license"), "groups": groups}
        return []
    if path.endswith("uv.lock"):
        return [
            (
                canonical(p["name"]),
                p["version"],
                {
                    a["hash"].removeprefix("sha256:")
                    for a in [*p.get("wheels", []), *([p["sdist"]] if p.get("sdist") else [])]
                },
            )
            for p in tomllib.loads(text)["package"]
            if "editable" not in p["source"]
        ]
    declarations[path] = {
        "groups": {
            "requirements": [
                line.strip()
                for line in text.splitlines()
                if re.match(r"^[\w.-]+", line) and not line.startswith("-")
            ]
        }
    }
    return requirements(text)


def npm_inputs(path: str, text: str, packages: dict) -> None:
    for folder, info in json.loads(text)["packages"].items():
        if not folder:
            continue
        name = info.get("name", folder.rsplit("node_modules/", 1)[-1])
        key = f"npm:{name}@{info['version']}"
        record = {
            "url": info["resolved"],
            "integrity": info["integrity"],
            "license": info.get("license") or "UNKNOWN",
        }
        previous = packages.setdefault(key, {**record, "scopes": []})
        if any(previous[k] != v for k, v in record.items()):
            raise ValueError(f"Conflicting registry records for {key}")
        scope = path + (" (dev)" if info.get("dev") else "")
        if scope not in previous["scopes"]:
            previous["scopes"].append(scope)


def discover(root: Path, config: dict, paths: list[str]) -> tuple[dict, dict, dict]:
    packages: dict = {}
    constraints: dict = {}
    inputs: dict = {}
    declarations: dict = {}
    for path in paths:
        if path.startswith(DIST):
            continue  # Generated outputs have a separate manifest, verified by external_licenses.
        name = Path(path).name
        if path.startswith("external-licenses/") and path not in config["documents"]:
            continue
        if (
            name in {"pyproject.toml", "uv.lock", "bootstrap.lock", "bootstrap.in"}
            or path.startswith("dodaios/realtime/local_server/pins/")
            or (name.startswith("requirements") and name.endswith((".txt", ".in", ".lock")))
        ):
            text = (root / path).read_text("utf8")
            for package, version, hashes in python_inputs(path, text, declarations):
                key = f"pypi:{package}@{version}"
                packages.setdefault(key, {"scopes": []})["scopes"].append(path)
                if hashes is not None:
                    constraints.setdefault(key, hashes.copy()).intersection_update(hashes)
            if name == "pyproject.toml":
                inputs[path] = digest(json.dumps(declarations[path], sort_keys=True))
                continue
        elif name == "package-lock.json":
            npm_inputs(path, (root / path).read_text("utf8"), packages)
        elif name == "package.json":
            manifest = json.loads((root / path).read_text("utf8"))
            lock = root / Path(path).with_name("package-lock.json")
            top = json.loads(lock.read_text("utf8"))["packages"][""]
            for field in (
                "dependencies",
                "devDependencies",
                "optionalDependencies",
                "peerDependencies",
            ):
                if manifest.get(field, {}) != top.get(field, {}):
                    raise ValueError(f"{path}: {field} out of sync with lock")
        elif Path(path).suffix[1:].lower() in ASSETS:
            data = (root / path).read_bytes()
            if name.lower().endswith((".svg", ".gltf")):
                data = data.replace(b"\r\n", b"\n")
            inputs[path] = hashlib.sha256(data).hexdigest()
            continue
        elif not (
            path.startswith("third_party/")
            or name in {"LOGOS.md", "SOURCES.md", "LICENSE", "NOTICE"}
            or path.endswith((".patch", ".template.json"))
            or path.startswith("dodaios/skills/builtin/skill-creator/references/")
            or path in config["watch"]
            or path in config["documents"]
        ):
            continue
        inputs[path] = digest((root / path).read_text("utf8"))
    for package, version in config["samples"].items():
        packages.setdefault(f"pypi:{package}@{version}", {"scopes": []})["scopes"].append(
            "unlocked sample"
        )
    check_declarations(packages, declarations, config)
    for path, expected in config.get("pinned_assets", {}).items():
        if inputs.get(path) != expected:
            raise ValueError(f"Verify asset source and update attribution for {path}")
    missing = (set(config["watch"]) | set(config["documents"])) - inputs.keys()
    if missing:
        raise ValueError(f"Missing tracked sources: {sorted(missing)}")
    return packages, constraints, inputs


def check_declarations(packages: dict, declarations: dict, config: dict) -> None:
    known = {key[5:].split("@")[0] for key in packages if key.startswith("pypi:")}
    for path, doc in declarations.items():
        for group, dependencies in doc["groups"].items():
            for item in dependencies:
                match = re.match(r"[\w.-]+", item)
                if not match:
                    raise ValueError(f"Unrecognized dependency in {path}: {item}")
                name = canonical(match[0])
                if name in config["local"]:
                    continue
                if name not in known:
                    raise ValueError(f"{path}: lock or select a reviewed sample for {item}")
                for key, record in packages.items():
                    if key.startswith(f"pypi:{name}@") and group != "requirements":
                        pin = re.search(r"==([\w.+-]+)", item)
                        if pin and pin[1] != key.split("@")[-1]:
                            continue
                        entry = f"{path} [{group}] {item}"
                        if entry not in record["scopes"]:
                            record["scopes"].append(entry)
