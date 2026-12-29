"""Only synthetic local releases and disposable, isolated install roots."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from station import PAGES, installer
from station.installer import EXECUTABLES, Installer, InstallError, check_member
from station.setup_copy import launcher_lease, verified_setup
from Tests.test_native_runtime import make_cook
from Tools.bundle import (
    NO_WINDOW_CREATIONFLAGS,
    build,
    build_package,
    compile_setup,
    sha256,
)
from Tools.Setup.station_entry import data_path


class InstallTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.work = Path(scratch.name).resolve()
        self.base = self.work / "User" / "Canopy"
        self.station = self.base / "Station"
        self.target = installer.host_target()
        self.assertIn(self.target, EXECUTABLES)
        self.executable = EXECUTABLES[self.target][0]
        self.cook, self.scene, self.binary = make_cook(
            self.work, self.target, machine=installer.machine_type()
        )
        self.inputs = self.cook.parent
        (self.binary.parent / "library.dll").write_bytes(b"runtime")
        (self.scene / "garden.cny").rename(self.scene / "campus.cny")
        (self.scene / "campus.cny").write_bytes(b"mesh")
        (self.scene / "notes.txt").write_bytes(b"development only")
        self.meta = build_package(
            self.cook, self.scene, self.station, "1.0.0-test", target=self.target
        )
        self.package = self.station / "Canopy.zip"
        self.manifest = self.station / "package.json"
        self.installer = Installer(self.base)

    def save_meta(self):
        self.manifest.write_text(json.dumps(self.meta), encoding="utf-8")

    def test_runtime_bundle_is_free_of_playtest_state_and_sample_downloaders(self):
        private = [
            "Canopy/Saved/Config/CrashReportClient/opaque/config.ini",
            "Canopy/Saved/Logs/dump.nv-gpudmp",
            "Canopy/Saved/Config/Settings.ini",
            "Canopy/Samples/PixelStreaming2/WebServers/get_ps_servers.bat",
            "Engine/Saved/Logs/client.log",
            "Engine/Saved/Config/Windows/Manifest.ini",
            "Engine/Plugins/Media/sAvEd/Config/Generated.ini",
            "Manifest_UFSFiles_Win64.txt",
        ]
        for name in [
            *private,
            "NOTICES.txt",
        ]:
            f = self.cook / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"fixture")
        meta = build_package(
            self.cook, self.scene, self.work / "Listing", "1.0.0-test", target=self.target
        )
        for name in private:
            self.assertNotIn(self.target + "/" + name, meta["files"])
        self.assertFalse(
            any("saved" in name.lower().split("/") for name in meta["files"])
        )
        self.assertIn(self.target + "/NOTICES.txt", meta["files"])

    def test_build_install_verify_reinstall_uninstall(self):
        self.assertFalse(self.installer.installed)
        self.assertFalse(self.installer.root.exists())
        self.assertEqual(self.installer.version, "1.0.0-test")
        with zipfile.ZipFile(self.package) as archive:
            expected = {
                self.executable,
                self.executable.rsplit("/", 1)[0] + "/library.dll",
                "Scene/campus.cny",
            }
            if self.target == "Mac":
                expected.add("Mac/Canopy.app/Contents/Info.plist")
            self.assertEqual(set(archive.namelist()), expected)
        status = self.installer.install()
        self.assertTrue(status["installed"])
        self.assertEqual(status["progress"], 100)
        self.assertEqual(status["bytes"], status["total"])
        self.assertTrue(Installer(self.base).verify())
        self.assertEqual(self.installer.exe.read_bytes(), self.binary.read_bytes())
        self.assertEqual((self.installer.scene / "campus.cny").read_bytes(), b"mesh")
        with patch.object(self.installer, "_extract", side_effect=AssertionError):
            self.installer.install()
        self.assertFalse(self.installer.uninstall()["installed"])
        self.assertFalse(self.installer.root.exists())
        self.assertTrue(self.package.is_file())
        self.installer.uninstall()
        self.assertTrue(self.installer.install()["installed"])
        self.assertEqual(list(self.base.glob("Preserved-*")), [])

    def test_survives_corrupt_archive_without_switching_existing_release(self):
        self.installer.install()
        (self.installer.scene / "campus.cny").write_bytes(b"edit")
        self.assertFalse(self.installer.verify())
        bad = bytearray(self.package.read_bytes())
        bad[1] ^= 1
        self.package.write_bytes(bad)
        with self.assertRaisesRegex(InstallError, "package_changed"):
            self.installer.install()
        self.assertEqual(self.installer.status()["error"], "package_changed")
        self.assertEqual((self.installer.scene / "campus.cny").read_bytes(), b"edit")
        self.assertEqual(list(self.base.glob(".canopy-*")), [])

    def test_verification_catches_extra_libraries_and_repair_keeps_the_file(self):
        self.installer.install()
        extra = self.installer.exe.parent / "unexpected.dll"
        extra.write_bytes(b"fixture")
        self.assertFalse(self.installer.verify())
        self.assertFalse(self.installer.installed)
        self.assertEqual(self.installer.status()["error"], "runtime_changed")
        self.assertTrue(self.installer.install()["installed"])
        self.assertFalse(extra.exists())
        self.assertEqual(
            next(self.base.glob("Preserved-*/**/unexpected.dll")).read_bytes(),
            b"fixture",
        )
        self.assertTrue(self.installer.verify())
        (self.installer.scene / "campus.cny").unlink()
        self.assertFalse(self.installer.installed)

    def test_only_a_fully_checked_and_untouched_game_starts_without_a_new_check(self):
        self.installer.install()
        self.assertFalse(self.installer.recognized())
        self.assertTrue(self.installer.verify())
        self.assertTrue(Installer(self.base).recognized())

        mesh = self.installer.scene / "campus.cny"
        original = mesh.read_bytes()
        mesh.write_bytes(original[::-1])
        self.assertFalse(self.installer.recognized())
        mesh.write_bytes(original)
        self.assertFalse(self.installer.recognized())
        self.assertTrue(self.installer.verify())
        self.assertTrue(self.installer.recognized())

        extra = self.installer.exe.parent / "unexpected.dll"
        extra.write_bytes(b"fixture")
        self.assertFalse(self.installer.recognized())
        extra.unlink()
        (self.base / installer.SEAL).write_text("0" * 64, encoding="ascii")
        self.assertFalse(self.installer.recognized())

    def test_bundle_retries_a_transient_windows_publish_lock(self):
        destination = self.work / "archive"
        locked = PermissionError("scanner")
        locked.winerror = 5
        rename = Path.rename
        failures = [locked]

        def lock_final_swap(source, target):
            if source.name == "release" and target == destination and failures:
                raise failures.pop()
            return rename(source, target)

        with patch.object(Path, "rename", lock_final_swap):
            build(out=destination, archive_only=True, reuse_package=self.package)
        self.assertEqual(failures, [])
        self.assertEqual(
            sha256(destination / "Station/Canopy.zip"), self.meta["sha256"]
        )

    def test_portable_build_reuses_only_verified_inputs_and_excludes_private_data(self):
        source = self.work / "project"
        for name in (
            "station/server.py",
            "station/installer.py",
            *("Portal/" + page for page in PAGES),
            "station/data-path.txt",
        ):
            target = source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if name == "station/installer.py":
                # The portable launcher binds the archive to the installer source.
                target.write_bytes(Path(installer.__file__).read_bytes())
            else:
                target.write_bytes(b"fixture")
        extra = source / "Portal/extra.jpg"
        extra.write_bytes(b"private")
        with self.assertRaisesRegex(ValueError, "Unexpected player resource"):
            build(
                out=self.work / "unlisted",
                project=source,
                portable=True,
                reuse_package=self.package,
            )
        self.assertFalse((self.work / "unlisted").exists())
        extra.unlink()
        portable = build(
            out=self.work / "portable",
            project=source,
            portable=True,
            reuse_package=self.package,
        )
        self.assertFalse((portable / "Station/station/data-path.txt").exists())
        self.assertEqual((portable / "Station/Portal/redwood.jpg").read_bytes(), b"fixture")
        self.assertEqual(sha256(portable / "Station/Canopy.zip"), self.meta["sha256"])
        self.assertEqual(Installer(portable).version, self.meta["version"])
        self.package.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "does not match"):
            build(
                out=self.work / "tampered",
                project=source,
                portable=True,
                reuse_package=self.package,
            )
        self.assertFalse((self.work / "tampered").exists())

    def test_preserves_saves_and_edited_files_on_repair_and_removal(self):
        self.installer.install()
        saved = self.installer.root / "Saved" / "Progress"
        saved.parent.mkdir()
        saved.write_bytes(b"notes")
        self.installer.exe.write_bytes(b"edited")
        self.installer.install()
        self.assertTrue(self.installer.verify())
        previous = next(self.base.glob("Preserved-*"))
        self.assertEqual((previous / "Saved/Progress").read_bytes(), b"notes")
        self.assertEqual((previous / self.executable).read_bytes(), b"edited")
        self.assertFalse((previous / "Scene/campus.cny").exists())
        self.installer.exe.write_bytes(b"other")
        self.installer.uninstall()
        self.assertEqual(
            {(p / self.executable).read_bytes() for p in self.base.glob("Preserved-*")},
            {b"edited", b"other"},
        )

    def test_preexisting_unmanaged_path_is_never_replaced(self):
        self.installer.root.mkdir()
        marker = self.installer.root / "untouched.txt"
        marker.write_bytes(b"owned by user")
        for action in (self.installer.install, self.installer.uninstall):
            with self.assertRaisesRegex(InstallError, "unmanaged_runtime"):
                action()
        self.assertEqual(marker.read_bytes(), b"owned by user")

    def test_rollback_if_rename_is_blocked(self):
        self.installer.install()
        self.installer.exe.write_bytes(b"previous")
        rename = Path.rename

        def fail_stage(source, target):
            if source.parent.name.startswith(".canopy-"):
                raise PermissionError("locked")
            return rename(source, target)

        with patch.object(Path, "rename", fail_stage):
            with self.assertRaisesRegex(InstallError, "io_error"):
                self.installer.install()
        self.assertEqual(self.installer.exe.read_bytes(), b"previous")
        self.assertEqual(list(self.base.glob(".canopy-*")), [])

    def test_short_lived_windows_file_lock_is_retried(self):
        busy = PermissionError("temporarily in use")
        busy.winerror = 32
        rename = Path.rename
        remaining = [busy, busy]

        def lock_twice(source, target):
            if remaining:
                raise remaining.pop()
            return rename(source, target)

        with (
            patch.object(Path, "rename", lock_twice),
            patch.object(installer.time, "sleep") as pause,
        ):
            self.installer.install()
        self.assertEqual(pause.call_count, 2)
        self.assertTrue(self.installer.verify())

    def test_cross_instance_lock_excludes_writers(self):
        with installer._exclusive(self.base / ".install.lock"):
            with self.assertRaisesRegex(InstallError, "busy"):
                self.installer.install()
        self.installer.install()
        self.assertTrue(self.installer.verify())

    def test_rejects_bad_names_and_case_collisions(self):
        for name in (
            "Windows/../outside",
            "/absolute",
            "Scene/canopy.ini",
            "Scene/file:cny",
            "Windows/case. ",
            "Windows/thing\\a",
            "Windows/nul.txt",
            "Windows//empty",
            "Windows/.",
            "Windows/f\x00ake",
            "Windows/C:/file",
            "Station/run.py",
        ):
            with (
                self.subTest(name=name),
                self.assertRaisesRegex(InstallError, "unsafe_path"),
            ):
                check_member(name)
        self.meta["files"]["Scene/CAMPUS.cny"] = self.meta["files"]["Scene/campus.cny"]
        self.save_meta()
        with self.assertRaisesRegex(InstallError, "duplicate_path"):
            Installer(self.base).install()

    def test_archive_cannot_inject_extras_or_links_even_with_matching_hash(self):
        for link in (False, True):
            with self.subTest(link=link):
                with zipfile.ZipFile(self.package, "w") as archive:
                    for name in self.meta["files"]:
                        info = zipfile.ZipInfo(name)
                        if link and name == self.executable:
                            info.external_attr = (stat.S_IFLNK | 0o777) << 16
                        archive.writestr(info, (self.inputs / name).read_bytes())
                    if not link:
                        archive.writestr("../escaped", b"bad")
                self.meta.update(
                    sha256=sha256(self.package), bytes=self.package.stat().st_size
                )
                self.save_meta()
                with self.assertRaisesRegex(InstallError, "bad_archive"):
                    Installer(self.base).install()
                self.assertFalse(self.installer.root.exists())
                self.assertFalse((self.base / "escaped").exists())

    def test_bad_inventory_hash_and_missing_package(self):
        self.meta["files"][self.executable]["sha256"] = "0" * 64
        self.save_meta()
        with self.assertRaisesRegex(InstallError, "bad_archive"):
            Installer(self.base).install()
        self.package.unlink()
        with self.assertRaisesRegex(InstallError, "missing_package"):
            self.installer.install()
        self.assertFalse(self.installer.root.exists())

    def test_pins_reject_replaced_inventory_or_package(self):
        with self.assertRaisesRegex(InstallError, "wrong_release"):
            Installer(self.base, expected_sha256="1" * 64).install()
        with patch.object(installer, "_RELEASE_PIN", None):
            installer.pin_release(sha256(self.package), sha256(self.manifest))
            self.meta.update(version="2.0.0")
            self.save_meta()
            with self.assertRaisesRegex(InstallError, "wrong_release"):
                Installer(self.base).install()

    def test_zero_disk_space_does_not_publish_partial_runtime(self):
        with patch.object(installer.shutil, "disk_usage") as usage:
            usage.return_value.free = 0
            with self.assertRaisesRegex(InstallError, "disk_space"):
                self.installer.install()
        self.assertFalse(self.installer.root.exists())
        self.assertEqual(list(self.base.glob(".canopy-*")), [])

    def test_data_marker_is_a_path_and_never_a_command(self):
        marker = self.base / "data-path.txt"
        for text in (
            "",
            "relative/path",
            str(self.work) + "\n--other",
            "//remote/share",
        ):
            marker.write_text(text, encoding="utf-8")
            self.assertIsNone(data_path(self.base))
        marker.write_text(str(self.work) + "\n", encoding="utf-8-sig")
        self.assertEqual(data_path(self.base), self.work)

    def test_reject_link_in_target_tree(self):
        outside = self.work / "outside"
        outside.mkdir()
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(outside), str(self.installer.root))
        else:
            self.installer.root.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(InstallError, "unsafe_path"):
            self.installer.install()
        self.assertEqual(list(outside.iterdir()), [])

    def native_setup(self, build_name):
        (self.station / "Canopy-Station.exe").write_bytes(b"synthetic launcher")
        for path in ("station/server.py", "Portal/index.html", "Portal/redwood.jpg"):
            target = self.station / path
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(b"fixture")
        work = self.work / build_name
        work.mkdir()
        setup = work / "Canopy-Setup.exe"
        compile_setup(self.station, work, setup, test_only=True)
        return setup

    def run_setup(self, setup, target):
        return subprocess.run(
            [str(setup), "--prepare-only"],
            cwd=self.work,
            env={**os.environ, "CANOPY_TEST_BASE": str(target)},
            timeout=30,
            creationflags=NO_WINDOW_CREATIONFLAGS,
            encoding="utf-8",
            check=False,
        ).returncode

    @unittest.skipUnless(os.name == "nt", "Windows bootstrapper")
    def test_native_setup_only_copies_and_verifies_the_cold_archive(self):
        target = self.work / "isolated"
        setup = self.native_setup("First")

        def execute():
            return self.run_setup(setup, target)

        self.assertEqual(execute(), 0)
        self.assertFalse((target / "Runtime").exists())
        self.assertEqual((target / "Station/Portal/redwood.jpg").read_bytes(), b"fixture")
        self.assertEqual(sha256(target / "Station/Canopy.zip"), self.meta["sha256"])
        self.assertEqual(sha256(target / "Station/Canopy-Setup.exe"), sha256(setup))
        self.assertEqual(execute(), 0)
        self.assertFalse(list(target.glob("PreviousStation-*")))
        (target / "Station/Portal/index.html").write_bytes(b"modified")
        self.assertEqual(execute(), 0)
        self.assertEqual(
            (target / "Station/Portal/index.html").read_bytes(), b"fixture"
        )
        self.assertEqual(
            (next(target.glob("PreviousStation-*")) / "Portal/index.html").read_bytes(),
            b"modified",
        )
        data = bytearray(setup.read_bytes())
        data[-1] ^= 1
        setup.write_bytes(data)
        self.assertEqual(execute(), 2)
        self.assertEqual(sha256(target / "Station/Canopy.zip"), self.meta["sha256"])
        self.assertFalse(list(target.glob(".station-*")))

    @unittest.skipUnless(os.name == "nt", "Windows bootstrapper")
    def test_legacy_in_use_directory_gets_the_same_upgrade_message(self):
        setup = self.native_setup("Legacy")
        target = self.work / "isolated"
        self.assertEqual(self.run_setup(setup, target), 0)
        station = target / "Station"
        (station / ".canopy-setup").unlink()
        (station / "Canopy-Setup.exe").unlink()
        with (station / "Canopy-Station.exe").open("rb"):
            self.assertEqual(self.run_setup(setup, target), 4)
        self.assertFalse((station / "Canopy-Setup.exe").exists())
        self.assertFalse(list(target.glob("PreviousStation-*")))
        self.assertEqual(self.run_setup(setup, target), 0)
        self.assertEqual(sha256(station / "Canopy-Setup.exe"), sha256(setup))

    @unittest.skipUnless(os.name == "nt", "Windows bootstrapper")
    def test_upgrade_waits_for_the_running_station_and_preserves_user_files(self):
        target = self.work / "isolated"
        setup = self.native_setup("First")
        self.assertEqual(self.run_setup(setup, target), 0)
        current = target / "Station"
        download = current / "Canopy-Setup.exe"
        runtime = Installer(target)
        runtime.install()
        retained = [
            target / "History.sqlite",
            target / "Models/part.cny",
            target / "data-path.txt",
            runtime.root / "Windows/Canopy/Saved/player.ini",
        ]
        for path in retained:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"preserve this")
        previous_pin = (self.meta["sha256"], sha256(self.manifest))
        self.meta["version"] = "2.0.0-test"
        self.save_meta()
        updated = self.native_setup("Second")
        launcher = current / "Canopy-Station.exe"
        with (
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "executable", str(launcher)),
            patch.object(installer, "_RELEASE_PIN", previous_pin),
            launcher_lease(),
        ):
            self.assertEqual(verified_setup(target), download)
            self.assertEqual(self.run_setup(setup, target), 0)
            self.assertEqual(self.run_setup(updated, target), 4)
            self.assertFalse(list(target.glob("PreviousStation-*")))
            self.assertEqual(sha256(download), sha256(setup))
            self.assertEqual(verified_setup(target), download)
            self.assertFalse(list(target.glob(".station-*")))
        self.assertEqual(self.run_setup(updated, target), 0)
        self.assertEqual(sha256(download), sha256(updated))
        (previous,) = target.glob("PreviousStation-*")
        self.assertEqual(sha256(previous / download.name), sha256(setup))
        for path in retained:
            self.assertEqual(path.read_bytes(), b"preserve this")
        self.assertFalse(Installer(target).installed)
        with (
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "executable", str(launcher)),
            patch.object(
                installer, "_RELEASE_PIN", (self.meta["sha256"], sha256(self.manifest))
            ),
            launcher_lease(),
        ):
            self.assertEqual(verified_setup(target), download)
            download.write_bytes(b"changed")
            self.assertIsNone(verified_setup(target))
        self.assertEqual(self.run_setup(updated, target), 0)
        self.assertEqual(sha256(download), sha256(updated))
        self.assertEqual(len(list(target.glob("PreviousStation-*"))), 2)


if __name__ == "__main__":
    unittest.main()
