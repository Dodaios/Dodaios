"""Synthetic self-contained downloads, using no real installation or launch."""

from __future__ import annotations

import hashlib
import io
import os
import sys
import tempfile
import unittest
import zipfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from station import installer
from station.setup_copy import launcher_lease, verified_setup


def digest(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


class SetupCopyTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        # macOS can supply /var/folders through an OS symlink. Start beneath
        # its physical target and retain every later alias check.
        self.root = Path(work.name).resolve(strict=True)
        self.directory = self.root / "Station"
        self.directory.mkdir()
        self.legacy = self.root / "Canopy-Setup.exe"
        self.legacy.write_bytes(b"old fixture")
        self.launcher = self.directory / "Canopy-Station.exe"
        self.setup = self.directory / "Canopy-Setup.exe"
        self.marker = self.directory / ".canopy-station"
        self.receipt = self.directory / ".canopy-setup"
        self.marker.write_bytes(b"dodaios-canopy")
        self.launcher.write_bytes(b"launcher")
        self.manifest = b"manifest"
        self.package = b"package"
        self.pin = digest(self.package), digest(self.manifest)
        self.stage()

    def stage(self, launcher=b"launcher", inventory=b"manifest", package=b"package"):
        source = io.BytesIO()
        with zipfile.ZipFile(source, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("Canopy-Station.exe", launcher)
            archive.writestr("package.json", inventory)
        self.compressed = source.getvalue()
        self.stub = b"MZ" + b"-" * 2046
        self.original = self.stub + self.compressed + package
        self.setup.write_bytes(self.original)
        fields = [
            digest(self.original),
            digest(self.launcher.read_bytes()),
            digest(self.manifest),
            digest(self.package),
            digest(self.compressed),
            str(len(self.compressed)),
            str(len(package)),
        ]
        self.receipt.write_bytes(("\r\n".join(fields) + "\r\n").encode("ascii"))

    @contextmanager
    def frozen(self):
        with (
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "executable", str(self.launcher)),
            patch.object(installer, "_RELEASE_PIN", self.pin),
        ):
            yield

    def test_only_unfrozen_development_can_use_the_old_fixture(self):
        self.assertEqual(verified_setup(self.root), self.legacy)
        with self.frozen():
            self.assertIsNone(verified_setup(self.root))
            with launcher_lease():
                self.assertEqual(verified_setup(self.root), self.setup)
                self.assertEqual(verified_setup(self.root), self.setup)
                self.assertIsNone(verified_setup(self.root / "another"))
                self.setup.unlink()
                self.assertIsNone(verified_setup(self.root))
            self.assertIsNone(verified_setup(self.root))
        self.legacy.unlink()
        self.assertIsNone(verified_setup(self.root))

    def test_check_every_region_again_on_each_download(self):
        with self.frozen(), launcher_lease():
            for at in (0, 8, len(self.stub) + 7, len(self.original) - 1):
                with self.subTest(offset=at):
                    changed = bytearray(self.original)
                    changed[at] ^= 1
                    self.setup.write_bytes(changed)
                    self.assertIsNone(verified_setup(self.root))
                    self.setup.write_bytes(self.original)
                    self.assertEqual(verified_setup(self.root), self.setup)
            self.setup.write_bytes(self.original + b"extra")
            self.assertIsNone(verified_setup(self.root))
            self.setup.write_bytes(self.original[:-1])
            self.assertIsNone(verified_setup(self.root))

    def test_replacing_copy_and_receipt_after_start_is_rejected(self):
        with self.frozen(), launcher_lease():
            old = self.receipt.read_bytes()
            self.setup.write_bytes(b"MZ!" + self.original[3:])
            self.receipt.write_bytes(
                old.replace(
                    digest(self.original).encode(),
                    digest(self.setup.read_bytes()).encode(),
                )
            )
            self.assertIsNone(verified_setup(self.root))

    def test_embedded_launcher_manifest_and_package_must_match_the_frozen_release(self):
        for args in (
            {"launcher": b"different build"},
            {"inventory": b"other release"},
            {"package": b"other archive"},
        ):
            self.stage(**args)
            with self.subTest(field=next(iter(args))), self.frozen(), launcher_lease():
                self.assertIsNone(verified_setup(self.root))
        self.stage()
        self.pin = digest(b"next release"), self.pin[1]
        with self.frozen(), launcher_lease():
            self.assertIsNone(verified_setup(self.root))

    def test_missing_damaged_or_unpinned_receipt_is_not_downloadable(self):
        initial = self.receipt.read_bytes()
        for bad in (
            b"",
            b"\xff",
            b"!" * 513,
            initial + b"extra",
            initial[:-3] + b"0\n",
        ):
            self.receipt.write_bytes(bad)
            with self.frozen(), launcher_lease():
                self.assertIsNone(verified_setup(self.root))
        self.receipt.unlink()
        with self.frozen(), launcher_lease():
            self.assertIsNone(verified_setup(self.root))
        self.receipt.write_bytes(initial)
        with (
            self.frozen(),
            patch.object(installer, "_RELEASE_PIN", None),
            launcher_lease(),
        ):
            self.assertIsNone(verified_setup(self.root))
        self.marker.unlink()
        with self.frozen(), launcher_lease():
            self.assertIsNone(verified_setup(self.root))

    def test_replaced_launcher_and_malformed_station_archive_are_rejected(self):
        with self.frozen(), launcher_lease():
            self.launcher.write_bytes(b"changed")
            self.assertIsNone(verified_setup(self.root))
        self.launcher.write_bytes(b"launcher")
        bad = b"-" * len(self.compressed)
        replaced = self.stub + bad + self.package
        self.setup.write_bytes(replaced)
        self.receipt.write_bytes(
            self.receipt.read_bytes()
            .replace(digest(self.compressed).encode(), digest(bad).encode())
            .replace(digest(self.original).encode(), digest(replaced).encode())
        )
        with self.frozen(), launcher_lease():
            self.assertIsNone(verified_setup(self.root))

    def test_aliases_are_never_served_even_when_their_contents_match(self):
        for path in (self.legacy, self.setup, self.receipt):
            alias = self.root / "alias"
            os.link(path, alias)
            if path == self.legacy:
                self.assertIsNone(verified_setup(self.root))
            else:
                with self.frozen(), launcher_lease():
                    self.assertIsNone(verified_setup(self.root))
            alias.unlink()
        # Windows accounts without link-creation privileges can still encounter
        # a directory junction. Use its lstat projection without creating one.
        original = Path.lstat

        def reparse(path):
            info = original(path)
            if path == self.directory:
                return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0x400)
            return info

        with self.frozen(), launcher_lease(), patch.object(Path, "lstat", reparse):
            self.assertIsNone(verified_setup(self.root))
