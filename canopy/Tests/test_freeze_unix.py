"""Test the source and frozen stations using disposable homes and synthetic cooked data."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from Tests.test_native_build import portable_fixture
from Tools import freeze_unix as freezer

from dodaios.ui.web import canopy_unix


class LauncherPlanTests(unittest.TestCase):
    def test_onedir_contains_the_portal_but_never_the_game_archive(self):
        for target in ("Mac", "Linux"):
            with self.subTest(target=target):
                args = freezer.command(target)
                self.assertIn("--onedir", args)
                self.assertNotIn("--onefile", args)
                self.assertEqual(args[args.index("--add-data") + 1], "Portal:Portal")
                self.assertNotIn("Canopy.zip", args)
                self.assertEqual(args[args.index("dodaios") - 1], "--exclude-module")
                self.assertEqual("--windowed" in args, target == "Mac")
                self.assertEqual("--osx-bundle-identifier" in args, target == "Mac")
        with self.assertRaises(ValueError):
            freezer.command("Windows")

    def test_clean_snapshot_preserves_binding_and_omits_unlisted_directories(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            project = portable_fixture(root, "Linux")
            station = project.out / "Release/Station"
            extra = station / "Portal/notes"
            extra.mkdir()
            (extra / "private.txt").write_text("never embedded", encoding="utf-8")
            work = root / "snapshot"
            work.mkdir()
            expected = freezer.program_digest(station, portable=True)
            freezer._snapshot(station, work, expected)
            self.assertEqual(
                (work / "station/installer.py").read_bytes(),
                (station / "station/installer.py").read_bytes(),
            )
            self.assertNotIn("pin_release(", (work / "launch.py").read_text(encoding="utf-8"))
            self.assertFalse((work / "Portal/notes").exists())
            self.assertEqual(
                (work / "Portal/redwood.jpg").read_bytes(),
                (project.root / "Portal/redwood.jpg").read_bytes(),
            )
            self.assertFalse((work / "Canopy.zip").exists())
            (station / "Portal/index.html").write_bytes(b"changed")
            other = root / "second"
            other.mkdir()
            with self.assertRaisesRegex(ValueError, "changed"):
                freezer._snapshot(station, other, expected)

    @patch.object(freezer, "host_target", return_value="Linux")
    def test_mismatch_and_changed_sources_stop_before_freezing(self, _):
        with tempfile.TemporaryDirectory() as temp:
            project = portable_fixture(Path(temp).resolve(), "Mac")
            release = project.out / "Release"
            with self.assertRaisesRegex(ValueError, "incompatible"):
                freezer.freeze(release, source=project.root)
            (release / "Station/station/server.py").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "source changed"):
                freezer.freeze(release, source=project.root)
            self.assertFalse((release / "Canopy").exists())

    @patch.object(freezer, "host_target", return_value="Mac")
    def test_never_overwrite_an_existing_bundle(self, _):
        with tempfile.TemporaryDirectory() as temp:
            release = Path(temp).resolve()
            (release / "Canopy.app").mkdir()
            with self.assertRaises(FileExistsError):
                freezer.freeze(release)


def probe(port: int, path: str, *, token: str = "", origin: str = "") -> tuple[int, bytes]:
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        headers = {"Origin": origin} if origin else {}
        if token:
            headers["X-Canopy-Session"] = token
        client.request("POST" if token else "GET", path, headers=headers)
        response = client.getresponse()
        return response.status, response.read()
    finally:
        client.close()


@unittest.skipUnless(
    os.environ.get("CANOPY_FREEZE_TEST") == "1" and freezer.host_target() in freezer.LAUNCHERS,
    "Set CANOPY_FREEZE_TEST=1 on a supported native Unix build host",
)
class NativeSmokeTests(unittest.TestCase):
    def exercise(self, command, folder, home, *, frozen, invalid=False):
        home.mkdir()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        args = [*command, "--no-open", "--port", str(port)]
        env = {
            "HOME": str(home),
            "TMPDIR": str(home),
            "LANG": "C.UTF-8",
            "PATH": str(home / "no-tools") if frozen else os.defpath,
        }
        with subprocess.Popen(
            args,
            cwd=folder,
            env=env,
            encoding="utf-8",
            creationflags=freezer.NO_WINDOW_CREATIONFLAGS,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as process:
            try:
                limit = time.monotonic() + 60
                while True:
                    if process.poll() is not None:
                        self.fail(
                            f"Station exited before readiness with status {process.returncode}"
                        )
                    try:
                        status, body = probe(port, "/ready")
                        break
                    except ConnectionRefusedError:
                        if time.monotonic() > limit:
                            self.fail("Timed out waiting for the local station")
                        time.sleep(0.1)
                self.assertEqual(status, 200)
                ready = json.loads(body)
                self.assertEqual(ready["app"], "dodaios-canopy")
                self.assertFalse(ready["installed"])
                self.assertEqual(ready["version"], "0.0.0" if invalid else self.version)
                self.assertEqual(probe(port, "/ready", origin="https://invalid.example")[0], 403)
                for asset in freezer.PAGES:
                    path = "/" if asset == "index.html" else "/" + asset
                    self.assertEqual(probe(port, path), (200, (self.portal / asset).read_bytes()))
                status, body = probe(port, "/session")
                self.assertEqual(status, 200)
                session = json.loads(body)
                self.assertEqual(session["error"], "wrong_release" if invalid else "")
                self.assertFalse(session["staging"])
                self.assertFalse(session["download"])
                self.assertEqual(session["phase_game"], "idle")
                response = probe(
                    port, "/manage/exit", token=session["token"], origin=f"http://127.0.0.1:{port}"
                )
                self.assertEqual(response[0], 200)
                self.assertEqual(process.wait(timeout=15), 0)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
        self.assertTrue((home / ".local/share/Dodaios/Canopy/Logs/Station.log").exists())
        self.assertFalse((home / ".local/share/Dodaios/Canopy/Runtime").exists())

    def test_source_and_frozen_station_serve_the_same_local_player(self):
        target = freezer.host_target()
        with tempfile.TemporaryDirectory(prefix="native station ") as temp:
            root = Path(temp).resolve()
            build = portable_fixture(root, target, freezer.machine_type())
            release = build.out / "Release"
            self.portal = build.root / "Portal"
            self.version = build.version
            self.exercise(
                [sys.executable, "-B", "-m", "station.server"],
                release / "Station",
                root / "source user",
                frozen=False,
            )
            # Exercise the actual CLI in a clean monorepo-shaped test checkout.
            tool = "Tools/freeze_unix.py"
            shutil.copyfile(freezer.ROOT / tool, build.root / tool)
            for name in ("dodaios/core/process_utils.py", "dodaios/ui/web/canopy_unix.py"):
                utils = Path(name)
                (build.root.parent / utils.parent).mkdir(parents=True)
                shutil.copyfile(freezer.ROOT.parent / utils, build.root.parent / utils)
            subprocess.run(
                build.plan()["freeze"],
                cwd=build.root,
                encoding="utf-8",
                check=True,
                timeout=360,
                creationflags=freezer.NO_WINDOW_CREATIONFLAGS,
            )
            report = json.loads((build.out / "launcher.json").read_text(encoding="utf-8"))
            self.assertEqual(report["platform"], target)
            self.assertEqual(report["launcher"], freezer.LAUNCHERS[target].as_posix())
            package = release / report["installer"]
            self.assertEqual(freezer.sha(package), report["installer_sha256"])
            location, launcher = canopy_unix.INSTALLATIONS[sys.platform]
            expanded = root / "install"
            mac = target == "Mac"
            extract = ["pkgutil", "--expand-full"] if mac else ["dpkg-deb", "--extract"]
            subprocess.run(
                [*extract, str(package), str(expanded)],
                check=True,
                encoding="utf-8",
                creationflags=freezer.NO_WINDOW_CREATIONFLAGS,
            )
            installed = expanded / ("Payload" if mac else location.relative_to("/"))
            self.assertEqual(
                freezer.sha(installed / "Station/Canopy.zip"), report["package_sha256"]
            )
            with patch.dict(canopy_unix.INSTALLATIONS, {sys.platform: (installed, launcher)}):
                # Package extraction here is intentionally unprivileged. The
                # desktop must refuse it without the system ownership check.
                with self.assertRaises(ValueError):
                    canopy_unix.verified_program(sys.platform)
                with patch.object(canopy_unix, "_managed"):
                    program = canopy_unix.verified_program(sys.platform)
                    self.exercise(
                        [str(program)], program.parent, root / "package user", frozen=True
                    )
                    (program.parent / "unexpected-library").write_bytes(b"extra")
                    with self.assertRaises(ValueError):
                        canopy_unix.verified_program(sys.platform)
            # Reproduce the smallest supported distribution without any external
            # Python sources, portal tree, game install or checkout references.
            shipped = root / "offline copy"
            (shipped / "Station").mkdir(parents=True)
            for name in ("package.json", "Canopy.zip"):
                shutil.copyfile(release / "Station" / name, shipped / "Station" / name)
            bundle = freezer.LAUNCHERS[target].parts[0]
            (release / bundle).rename(shipped / bundle)
            command = [str(shipped / freezer.LAUNCHERS[target])]
            self.exercise(command, shipped, root / "frozen user", frozen=True)
            manifest = shipped / "Station/package.json"
            manifest.write_bytes(manifest.read_bytes() + b"\n")
            self.exercise(command, shipped, root / "tamper user", frozen=True, invalid=True)
