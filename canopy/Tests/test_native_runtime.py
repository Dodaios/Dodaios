"""Synthetic platform packages. No supplied native binaries are executed."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import plistlib
import shutil
import stat
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from station import installer, process, server
from station.installer import EXECUTABLES, Installer, InstallError, machine_type
from Tools.bundle import build, build_package, cooked_root
from Tools.verify_release import LIBRARIES, verify


def native_fixture(target: str, machine: str | None = None) -> bytes:
    """Only enough of a file header to identify its target and executable kind."""
    if target == "Linux":
        return b"\x7fELF\x02\x01\x01".ljust(16, b"\0") + struct.pack("<HHI", 3, 62, 1).ljust(
            48, b"\0"
        )
    if target == "Mac":
        cpu = 0x0100000C if (machine or machine_type()) == "arm64" else 0x01000007
        return struct.pack("<IIII", 0xFEEDFACF, cpu, 0, 2).ljust(32, b"\0")
    if target == "Windows":
        return b"MZ" + bytes(62)
    raise ValueError("No matching test runtime")


def make_cook(
    work: Path, target: str, slot: int = 0, machine: str = "x86_64"
) -> tuple[Path, Path, Path]:
    source = work / "cook"
    binary = source / EXECUTABLES[target][slot]
    binary.parent.mkdir(parents=True)
    binary.write_bytes(native_fixture(target, machine))
    binary.chmod(0o755)
    if target == "Mac":
        (binary.parent.parent / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleExecutable": "Canopy", "CFBundlePackageType": "APPL"})
        )
    scene = source / "Scene"
    scene.mkdir()
    (scene / "garden.cny").write_bytes(b"synthetic geometry")
    return source / target, scene, binary


class NativePackageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name).resolve()
        self.base = self.work / "User" / "Canopy"
        self.station = self.base / "Station"

    def test_native_archives_resolve_flat_and_nested_layouts_without_guessing(self):
        for platform, binaries in EXECUTABLES.items():
            with self.subTest(platform=platform):
                folder = self.work / platform / "Game"
                with self.assertRaises(ValueError):
                    cooked_root(folder, platform)
                executable = Path(binaries[0]).relative_to(platform)
                nested = folder / platform / executable
                nested.parent.mkdir(parents=True)
                nested.write_bytes(native_fixture(platform))
                self.assertEqual(cooked_root(folder, platform), folder / platform)
                self.assertEqual(cooked_root(folder / platform, platform), folder / platform)
                direct = folder / executable
                direct.parent.mkdir(parents=True, exist_ok=True)
                direct.write_bytes(native_fixture(platform))
                with self.assertRaises(ValueError):
                    cooked_root(folder, platform)

    def test_platform_detection_has_no_unknown_fallback(self):
        for os_id, cpu, expected in (
            ("linux", "x86_64", "Linux"),
            ("linux", "aarch64", None),
            ("darwin", "arm64", "Mac"),
            ("darwin", "x86_64", "Mac"),
            ("win32", "AMD64", "Windows"),
            ("mystery", "x86_64", None),
        ):
            with (
                self.subTest(os_id=os_id, cpu=cpu),
                patch.object(installer.sys, "platform", os_id),
                patch.object(installer.platform, "machine", return_value=cpu),
            ):
                self.assertEqual(installer.host_target(), expected)

    def test_windows_missing_processor_environment_uses_the_python_build_tag(self):
        for tag, expected in (("win-amd64", "Windows"), ("win-arm64", None), ("win32", None)):
            with (
                self.subTest(tag=tag),
                patch.object(installer.sys, "platform", "win32"),
                patch.object(installer.platform, "machine", return_value=""),
                patch.object(installer.sysconfig, "get_platform", return_value=tag),
            ):
                self.assertEqual(installer.host_target(), expected)

    def test_portable_launcher_keeps_its_package_outside_the_writable_profile(self):
        release = self.work / "Release"
        for system, relative in (
            ("linux", "Canopy/Canopy"),
            ("darwin", "Canopy.app/Contents/MacOS/Canopy"),
        ):
            with (
                self.subTest(system=system),
                patch.object(process.sys, "platform", system),
                patch.object(process.sys, "frozen", True, create=True),
                patch.object(process.sys, "executable", str(release / relative)),
                patch.object(process, "release_is_bound", return_value=True),
            ):
                self.assertEqual(process.bundled_package(), release / "Station" / "Canopy.zip")
        with patch.object(process, "release_is_bound", return_value=False):
            self.assertIsNone(process.bundled_package())

    @patch.object(installer, "machine_type", return_value="x86_64")
    def test_round_trip_each_layout_and_preserve_execute_bits(self, _):
        for target in EXECUTABLES:
            for index, name in enumerate(EXECUTABLES[target]):
                with self.subTest(target=target, layout=index):
                    root = self.work / f"{target}-{index}"
                    source, scene, exe = make_cook(root, target, index)
                    library = exe.parent / "library.dat"
                    library.write_bytes(b"read only")
                    helper = exe.parent / "EpicWebHelper"
                    helper.write_bytes(b"not run")
                    helper.chmod(0o755)
                    release = build(
                        out=root / "release", scene=scene, portable=True, **{target.lower(): source}
                    )
                    self.assertFalse((release / "Canopy-Setup.exe").exists())
                    with patch.object(installer, "host_target", return_value=target):
                        setup = Installer(release)
                        self.assertEqual(setup.exe, setup.root / name)
                        self.assertTrue(setup.install()["installed"])
                        self.assertTrue(setup.verify())
                        if target != "Windows" and os.name != "nt":
                            self.assertTrue(os.access(setup.exe, os.X_OK))
                            self.assertTrue(os.access(setup.exe.parent / helper.name, os.X_OK))
                            self.assertFalse(os.access(setup.exe.parent / library.name, os.X_OK))
                            setup.exe.chmod(0o644)
                            self.assertFalse(setup.verify())
                            setup.exe.chmod(0o755)
                        self.assertFalse(setup.uninstall()["installed"])
                        self.assertFalse(setup.root.exists())

    def test_foreign_archive_never_replaces_any_runtime(self):
        windows, scene, _ = make_cook(self.work, "Windows")
        build_package(windows, scene, self.station, "1.0")
        for target in ("Mac", "Linux", None):
            with (
                self.subTest(target=target),
                patch.object(installer, "host_target", return_value=target),
            ):
                client = Installer(self.base)
                self.assertEqual(client.status()["error"], "wrong_platform")
                self.assertFalse(client.installed)
                with self.assertRaisesRegex(InstallError, "wrong_platform"):
                    client.install()
                self.assertFalse(client.root.exists())

    def test_mixed_platform_roots_are_not_valid(self):
        cooked, scene, _ = make_cook(self.work, "Linux")
        meta = build_package(cooked, scene, self.station, "1.2", target="Linux")
        meta["files"][installer.EXE] = meta["files"][EXECUTABLES["Linux"][0]]
        with self.assertRaisesRegex(InstallError, "unsafe_path"):
            installer.check_inventory(meta["files"], "Linux")
        meta["format"] = 1
        path = self.station / "package.json"
        path.write_text(json.dumps(meta), encoding="utf-8")
        with self.assertRaisesRegex(InstallError, "bad_manifest"):
            installer.read_manifest(path)

    def test_portable_only_and_single_input_rule(self):
        cooked, scene, _ = make_cook(self.work, "Linux")
        for selected in ({"linux": cooked}, {"linux": cooked, "mac": cooked}):
            with self.subTest(inputs=selected), self.assertRaises(ValueError):
                build(out=self.base, scene=scene, **selected)
            self.assertFalse(self.base.exists())

    def test_renamed_windows_or_wrong_architecture_executable_is_rejected(self):
        linux = native_fixture("Linux")
        for data in (native_fixture("Windows"), linux[:18] + b"\xb7\x00" + linux[20:], b""):
            with (
                self.subTest(data=data[:4]),
                self.assertRaisesRegex(InstallError, "wrong_platform"),
            ):
                installer.native_cpus("Linux", data, len(data))
        cooked, scene, exe = make_cook(self.work, "Mac")
        exe.write_bytes(linux)
        with self.assertRaisesRegex(InstallError, "wrong_platform"):
            build(out=self.base, mac=cooked, scene=scene, portable=True)
        self.assertFalse(self.base.exists())

    def test_macos_architecture_bundle_metadata_and_universal_table(self):
        cooked, scene, exe = make_cook(self.work, "Mac", machine="arm64")
        info = exe.parent.parent / "Info.plist"
        valid = info.read_bytes()
        for document in (b"<broken", plistlib.dumps({"CFBundleExecutable": "other"})):
            info.write_bytes(document)
            with self.assertRaisesRegex(InstallError, "bad_manifest"):
                build(out=self.base, mac=cooked, scene=scene, portable=True)
        info.write_bytes(valid)
        metadata = build_package(cooked, scene, self.station, "1", target="Mac")
        self.assertEqual(metadata["architectures"], ["arm64"])
        with (
            patch.object(installer, "host_target", return_value="Mac"),
            patch.object(installer, "machine_type", return_value="x86_64"),
        ):
            self.assertEqual(Installer(self.base).status()["error"], "wrong_platform")
        header = struct.pack(">II", 0xCAFEBABE, 2)
        header += struct.pack(">IIIII", 0x01000007, 0, 48, 32, 0)
        header += struct.pack(">IIIII", 0x0100000C, 0, 80, 32, 0)
        fat = header + native_fixture("Mac", "x86_64") + native_fixture("Mac", "arm64")
        self.assertEqual(installer.native_cpus("Mac", fat, len(fat)), ["arm64", "x86_64"])
        with self.assertRaisesRegex(InstallError, "wrong_platform"):
            installer.native_cpus("Mac", header, len(header))

    def test_framework_aliases_must_use_declared_targets(self):
        at = "Mac/Canopy.app/Contents/Frameworks/Browser.framework"
        files = {
            at + "/Versions/A/Browser": {},
            at + "/Versions/A/Resources/resources.pak": {},
        }
        links = {
            at + "/Versions/Current": "A",
            at + "/Browser": "Versions/Current/Browser",
            at + "/Resources": "Versions/Current/Resources",
        }
        installer.check_aliases(files, links, "Mac")
        for name, value in (
            ("/Versions/Current", "../../outside"),
            ("/Versions/Current", "Current"),
            ("/Browser", "/Applications/another"),
            ("/Browser", "Versions/Current/Resources"),
            ("/Resources", "Versions/../Resources"),
            ("/Resources", "Versions/C/Resources"),
            ("/Browser/More", "Versions/A/More"),
            ("/Resources", "Versions//Resources"),
        ):
            with self.subTest(name=name, value=value), self.assertRaises(InstallError):
                installer.check_aliases(files, {**links, at + name: value}, "Mac")
        with self.assertRaises(InstallError):
            installer.check_aliases(files, links, "Linux")

    @unittest.skipIf(os.name == "nt", "Native symlink and executable mode semantics")
    def test_framework_alias_round_trip_and_changed_link(self):
        cooked, scene, exe = make_cook(self.work, "Mac")
        framework = exe.parent.parent / "Frameworks/Browser.framework"
        resource = framework / "Versions/A/Resources/data.pak"
        resource.parent.mkdir(parents=True)
        resource.write_bytes(b"resource")
        (framework / "Versions/Current").symlink_to("A", target_is_directory=True)
        (framework / "Resources").symlink_to("Versions/Current/Resources", target_is_directory=True)
        build_package(cooked, scene, self.station, "1", target="Mac")
        with (
            patch.object(installer, "host_target", return_value="Mac"),
            patch.object(installer, "machine_type", return_value="x86_64"),
        ):
            client = Installer(self.base)
            self.assertTrue(client.install()["installed"])
            self.assertTrue(client.verify())
            deployed = client.exe.parent.parent / "Frameworks/Browser.framework/Resources"
            self.assertEqual((deployed / "data.pak").read_bytes(), b"resource")
            deployed.unlink()
            deployed.symlink_to(self.work, target_is_directory=True)
            self.assertFalse(client.verify())
            self.assertFalse(client.uninstall()["installed"])

    @unittest.skipIf(os.name == "nt", "Native shared library alias semantics")
    def test_shared_library_aliases_are_local_regular_files(self):
        linux, scene, exe = make_cook(self.work, "Linux")
        library = exe.parent / "libplayer.so.1"
        library.write_bytes(b"runtime")
        link = exe.parent / "libplayer.so"
        link.symlink_to(library.name)
        meta = build_package(linux, scene, self.station, "1", target="Linux")
        with zipfile.ZipFile(self.station / "Canopy.zip") as packed:
            path = str(Path(EXECUTABLES["Linux"][0]).parent / link.name)
            self.assertEqual(packed.read(path), library.read_bytes())
            self.assertEqual(meta["files"][path]["size"], 7)
        link.unlink()
        link.symlink_to(self.work / "private.so")
        with self.assertRaisesRegex(ValueError, "Linked"):
            build_package(linux, scene, self.work / "invalid", "1", target="Linux")

    @patch.object(installer, "host_target", return_value="Linux")
    @patch.object(installer, "machine_type", return_value="x86_64")
    def test_mode_bypass_and_injected_libraries_are_rejected(self, *_):
        linux, scene, _ = make_cook(self.work, "Linux")
        meta = build_package(linux, scene, self.station, "1", target="Linux")
        client = Installer(self.base)
        self.assertTrue(client.install()["installed"])
        extra = client.exe.parent / "librogue.so.2"
        extra.write_bytes(b"unlisted")
        self.assertFalse(client.verify())
        archive = self.station / "Canopy.zip"
        with zipfile.ZipFile(archive) as source:
            entries = [(member, source.read(member)) for member in source.infolist()]
        with zipfile.ZipFile(archive, "w") as packed:
            for entry, content in entries:
                if entry.filename == EXECUTABLES["Linux"][0]:
                    entry.external_attr = (stat.S_IFREG | 0o4755) << 16
                packed.writestr(entry, content)
        meta.update(
            bytes=archive.stat().st_size, sha256=hashlib.sha256(archive.read_bytes()).hexdigest()
        )
        (self.station / "package.json").write_text(json.dumps(meta), encoding="utf-8")
        with self.assertRaisesRegex(InstallError, "bad_archive"):
            Installer(self.base).install()
        self.assertEqual(extra.read_bytes(), b"unlisted")

    def test_portable_verification_includes_cef_and_active_bindings(self):
        for target in ("Linux", "Mac"):
            with self.subTest(target=target):
                work = self.work / target
                cooked, scene, exe = make_cook(work, target)
                project = work / "source"
                for folder in ("station", "Portal"):
                    shutil.copytree(
                        Path(__file__).resolve().parents[1] / folder,
                        project / folder,
                        ignore=shutil.ignore_patterns("__pycache__"),
                    )
                for name in LIBRARIES:
                    (scene / (name + ".cny")).write_bytes(b"library")
                shutil.copytree(scene, project / "Saved" / "Scene")
                if target == "Linux":
                    browser = cooked / "Engine/Binaries/ThirdParty/CEF3/Linux"
                    engine = browser / "libcef.so"
                else:
                    browser = (
                        exe.parent.parent
                        / "Frameworks/Chromium Embedded Framework.framework/Versions/A"
                    )
                    engine = browser / "Chromium Embedded Framework"
                browser.mkdir(parents=True)
                engine.write_bytes(b"CEF")
                (browser / "icudtl.dat").write_bytes(b"data")
                (browser / "resources.pak").write_bytes(b"resources")
                helper = cooked / "Engine/Binaries" / target / "EpicWebHelper"
                helper.parent.mkdir(parents=True)
                helper.write_bytes(b"helper")
                helper.chmod(0o755)
                release = build(
                    out=work / "release",
                    scene=scene,
                    project=project,
                    portable=True,
                    **{target.lower(): cooked},
                )
                result = verify(release, source=project, portable=True)
                self.assertEqual(result["platform"], target)
                self.assertIn("EpicWebHelper", result["display_runtime"])
                artwork = release / "Station/Portal/redwood.jpg"
                original = artwork.read_bytes()
                artwork.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "Station source changed"):
                    verify(release, source=project, portable=True)
                artwork.write_bytes(original)
                with self.assertRaisesRegex(ValueError, "Unix"):
                    verify(release, source=project)
                launch = release / "Station/station/installer.py"
                self.assertIn(result["package_sha256"], launch.read_text(encoding="utf-8"))
                launch.write_text("changed", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "Station source changed"):
                    verify(release, source=project, portable=True)

    def test_linux_without_display_and_bound_release_have_no_shell_fallback(self):
        display = {"DISPLAY": "", "WAYLAND_DISPLAY": ""}
        with patch.object(server.sys, "platform", "linux"), patch.dict(os.environ, display):
            self.assertTrue(server.options([]).no_open)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                server.options(["--game", "Windows/Canopy.exe"])
        with patch.object(server, "release_is_bound", return_value=True):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                server.options(["--editor", "other"])


class NativeLaunchTests(unittest.IsolatedAsyncioTestCase):
    def test_linux_renderer_does_not_load_frozen_python_libraries(self):
        private = {"LD_LIBRARY_PATH": "/private/launcher", "DISPLAY": ":1"}
        with (
            patch.object(sys, "platform", "linux"),
            patch.object(sys, "frozen", True, create=True),
            patch.dict(os.environ, private, clear=True),
        ):
            self.assertEqual(process.renderer_environment(), {"DISPLAY": ":1"})
            os.environ["LD_LIBRARY_PATH_ORIG"] = "/vendor"
            self.assertEqual(
                process.renderer_environment(), {"DISPLAY": ":1", "LD_LIBRARY_PATH": "/vendor"}
            )
            self.assertEqual(os.environ["LD_LIBRARY_PATH"], "/private/launcher")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name).resolve()

    async def test_mismatched_target_never_starts_renderer(self):
        cooked, scene, _ = make_cook(self.work, "Windows")
        base = self.work / "base"
        build_package(cooked, scene, base / "Station", "1")
        with (
            patch.object(installer, "host_target", return_value="Linux"),
            patch.object(
                process.asyncio, "create_subprocess_exec", new_callable=AsyncMock
            ) as start,
        ):
            args = server.options(["--base", str(base), "--no-open"])
            link = SimpleNamespace(reopen=AsyncMock(), port=10000, nonce="unused")
            game = process.Game(args, link)
            self.assertEqual(game.status()["error"], "wrong_platform")
            self.assertFalse(game.status()["installed"])
            await game.launch()
            self.assertEqual(game.state, "missing")
            link.reopen.assert_not_awaited()
            start.assert_not_awaited()

    async def test_untouched_game_starts_at_once_and_a_failed_check_stops_it(self):
        target = installer.host_target()
        cooked, scene, _ = make_cook(self.work, target, machine=machine_type())
        base = self.work / "base"
        build_package(cooked, scene, base / "Station", "1", target=target)
        args = server.options(["--base", str(base), "--no-open"])
        link = SimpleNamespace(
            reopen=AsyncMock(), port=10000, nonce="unused", send=lambda _: None, reset=lambda: None
        )
        game = process.Game(args, link)
        game.installer.install()
        renderer = SimpleNamespace(pid=1, returncode=None, wait=AsyncMock())
        with patch.object(
            process.asyncio, "create_subprocess_exec", AsyncMock(return_value=renderer)
        ) as start:
            await game.launch()
            self.assertFalse(game.unverified, "The first start hashes every file")
            await game.stop()

            with patch.object(game.installer, "verify") as full:
                await game.launch()
                full.assert_not_called()
            self.assertTrue(game.unverified)
            self.assertEqual(start.await_count, 2)

            (game.installer.scene / "garden.cny").write_bytes(b"other bytes in there")
            await game.verify_running()
        self.assertEqual(renderer.wait.await_count, 2)
        self.assertFalse(game.alive)
        self.assertEqual(game.state, "damaged")
