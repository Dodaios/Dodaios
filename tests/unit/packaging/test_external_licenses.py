"""Regression coverage for the offline gate and registry reader."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import tarfile
import zipfile
from pathlib import Path

import pytest

from scripts import external_licenses as licenses
from scripts.packaging import license_archives as archives
from scripts.packaging import license_inventory as inventory


def test_platform_pins_keep_all_hashes() -> None:
    h = "a" * 64
    other = "b" * 64
    line = (
        f'Demo_pkg==1.0 ; sys_platform == "linux" \\\n --hash=sha256:{h} \\\n --hash=sha256:{other}'
    )
    assert inventory.requirements(line + "\nDemo.pkg==2") == [
        ("demo-pkg", "1.0", {h, other}),
        ("demo-pkg", "2", None),
    ]


def test_nested_node_versions_keep_scopes_and_integrity() -> None:
    packages: dict = {}
    item = {"version": "2", "license": "MIT", "integrity": "sha512-test", "resolved": "url"}
    text = json.dumps(
        {
            "packages": {
                "": {},
                "node_modules/@a/lib": item,
                "node_modules/p/node_modules/@a/lib": {**item, "version": "1", "dev": True},
            }
        }
    )
    inventory.npm_inputs("shell", text, packages)
    assert packages["npm:@a/lib@1"]["scopes"] == ["shell (dev)"]
    assert packages["npm:@a/lib@2"]["integrity"] == "sha512-test"
    with pytest.raises(ValueError, match="Conflicting"):
        inventory.npm_inputs("web", text.replace("MIT", "SSPL"), packages)


@pytest.mark.parametrize(
    "label",
    [
        "UNKNOWN",
        "SSPL-1.0",
        "LicenseRef-Proprietary",
        "CC-BY-NC-4.0",
        "AGPL-3.0",
        "MIT AND GPL-2.0-only",
        "MIT OR unrecognized",
    ],
)
def test_unlisted_terms_are_flagged_even_with_text(label: str) -> None:
    record = {"license": label, "documents": {"LICENSE": "hash"}}
    assert licenses.review(record, {"standard": ["MIT"]}, {"hash": "x" * 500})


def test_permissive_metadata_does_not_hide_missing_text_or_embedded_gpl() -> None:
    record = {"license": "MIT", "documents": {"NOTICE.txt": "n"}}
    assert licenses.review(record, {"standard": ["MIT"]}, {"n": "x" * 400})
    record["documents"] = {"LICENSE": "l"}
    texts = {"l": "x" * 400 + "\nGNU GENERAL PUBLIC LICENSE\n"}
    assert "embedded" in licenses.review(record, {"standard": ["MIT"]}, texts)[0]


def test_wheel_keeps_nested_notices_and_skips_code(tmp_path: Path) -> None:
    file = tmp_path / "wheel"
    with zipfile.ZipFile(file, "w") as archive:
        archive.writestr("lib/licenses/MIT.txt", "a\r\nb")
        archive.writestr("lib/ThirdPartyNotices.txt", "notice")
        archive.writestr("lib/LICENSE.py", "raise RuntimeError")
        archive.writestr("lib/icons/license.svg", "<svg/>")
    assert archives.documents(file) == {
        "lib/licenses/MIT.txt": "a\nb\n",
        "lib/ThirdPartyNotices.txt": "notice\n",
    }


def test_tarball_is_never_extracted_and_cache_is_verified(tmp_path: Path) -> None:
    file = tmp_path / "archive"
    with tarfile.open(file, "w:gz") as archive:
        info = tarfile.TarInfo("../LICENSE")
        info.size = 3
        archive.addfile(info, io.BytesIO(b"MIT"))
    assert archives.documents(file) == {"../LICENSE": "MIT\n"}
    assert not (tmp_path.parent / "LICENSE").exists()
    sri = "sha512-" + base64.b64encode(hashlib.sha512(file.read_bytes()).digest()).decode()
    url = "https://registry.npmjs.org/example"
    archives.download(url, file, sri)
    file.write_bytes(b"modified")
    with pytest.raises(ValueError, match="Integrity"):
        archives.download(url, file, sri)
    with pytest.raises(ValueError, match="Unreviewed source"):
        archives.download("file:///example", file, sri)


def test_deduplication_does_not_lose_attribution_or_accept_edits() -> None:
    records = {"npm:a@1": {"documents": {}}, "pypi:b@2": {"documents": {}}}
    texts: dict = {}
    for record in records.values():
        licenses.add_documents(record, {"COPYING": "shared terms"}, texts)
    rendered = licenses.render(records, texts, {"notices": [], "documents": {}})
    assert rendered.count("shared terms") == 1
    assert all(name in rendered for name in records)
    assert licenses.parse_texts(rendered) == texts
    with pytest.raises(ValueError, match="Notice text changed"):
        licenses.parse_texts(rendered.replace("shared terms", "changed terms"))


def test_manifest_and_asset_drift(tmp_path: Path) -> None:
    path = tmp_path / "pyproject.toml"
    path.write_text('[project]\ndependencies = ["new-library>=1"]', encoding="utf8")
    config = {"watch": [], "documents": {}, "samples": {}, "local": []}
    with pytest.raises(ValueError, match="new-library"):
        inventory.discover(tmp_path, config, [path.name])
    asset = tmp_path / "model.onnx"
    asset.write_bytes(b"weights")
    config["pinned_assets"] = {asset.name: "wrong"}
    with pytest.raises(ValueError, match="model.onnx"):
        inventory.discover(tmp_path, config, [asset.name])


def test_offline_snapshot_rejects_changed_inputs_or_unlocked_archive() -> None:
    index = {"packages": {"pypi:a@1": {"sha256": "wrong"}}, "inputs": {}}
    with pytest.raises(ValueError, match="manifest"):
        licenses.verify({}, {}, index, {}, {"package.json": "new"})
    with pytest.raises(ValueError, match="Archive not in lock"):
        licenses.verify({"pypi:a@1": {}}, {"pypi:a@1": {"expected"}}, index, {}, {})


def test_generated_bundle_is_checked_separately_from_source_assets(tmp_path: Path) -> None:
    from scripts.packaging import bundle_inventory as bundle

    config = {"watch": [], "documents": {}, "samples": {}, "local": []}
    source = tmp_path / "source.png"
    source.write_bytes(b"source")
    dist = tmp_path / bundle.DIST
    dist.mkdir(parents=True)
    (dist / "index.html").write_text("<html></html>", encoding="utf-8")
    (dist / "style.css.gz").write_bytes(b"compressed")
    public = tmp_path / "dodaios/ui/web/frontend/public"
    public.mkdir(parents=True)
    (public / bundle.NOTICE).write_text("Credits", encoding="utf-8")
    notice = dist / bundle.NOTICE
    notice.write_text(
        bundle.SEPARATOR.join(["Credits", bundle.HEADING, "demo@1.2.3\n\nTerms"]),
        encoding="utf-8",
    )
    paths = [source.name, *(p.relative_to(tmp_path).as_posix() for p in dist.iterdir())]
    with pytest.raises(ValueError, match="missing"):
        bundle.verify(tmp_path, paths, {})
    bundle.write(tmp_path, paths)
    paths.append(bundle.MANIFEST)
    with pytest.raises(ValueError, match="demo@1.2.3"):
        bundle.verify(tmp_path, paths, {})
    bundle.verify(tmp_path, paths, {"npm:demo@1.2.3": {}})
    _, _, inputs = inventory.discover(tmp_path, config, paths)
    assert inputs == {"source.png": hashlib.sha256(b"source").hexdigest()}

    (dist / "style.css.gz").write_bytes(b"changed")
    with pytest.raises(ValueError, match="digest"):
        bundle.verify(tmp_path, paths, {"npm:demo@1.2.3": {}})
    with pytest.raises(ValueError, match="digest"):
        bundle.verify(tmp_path, [p for p in paths if not p.endswith(".gz")], {})
    with pytest.raises(ValueError, match="missing"):
        bundle.verify(tmp_path, [p for p in paths if not p.endswith(bundle.NOTICE)], {})
