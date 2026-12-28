"""Build plan and failure-path checks without an engine or a graphics context."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from Tests.test_native_runtime import make_cook
from Tools import build_native as native


def portable_fixture(work: Path, target: str, machine: str = "x86_64") -> native.Build:
    """Create a verified synthetic release without any native engine tools."""
    cooked, scene, exe = make_cook(work, target, machine=machine)
    project = work / "project"
    for folder in ("station", "Portal"):
        shutil.copytree(
            native.ROOT / folder,
            project / folder,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    (project / "Tools").mkdir()
    for file in ("Tools/bundle.py", "Tools/verify_release.py", "package.json"):
        shutil.copyfile(native.ROOT / file, project / file)
    for name in native.ART:
        (scene / f"{name}.cny").write_bytes(b"geometry")
    shutil.copytree(scene, project / "Saved/Scene")
    helper = cooked / "Engine/Binaries" / target / "EpicWebHelper"
    helper.parent.mkdir(parents=True)
    helper.write_bytes(b"helper")
    helper.chmod(0o755)
    if target == "Linux":
        engine = cooked / "Engine/Binaries/ThirdParty/CEF3/Linux/libcef.so"
    else:
        engine = (
            exe.parent.parent
            / "Frameworks/Chromium Embedded Framework.framework/Versions/A"
            / "Chromium Embedded Framework"
        )
    (engine.parent / "Resources").mkdir(parents=True)
    engine.write_bytes(b"CEF")
    for resource in ("icudtl.dat", "resources.pak"):
        (engine.parent / "Resources" / resource).write_bytes(b"data")
    config = native.Build(target, work / "Engine", work / "release", "blender", root=project)
    shutil.copytree(cooked, config.out / "Game" / target)
    plan = config.plan()
    for step in ("package", "verify"):
        run = subprocess.run(
            plan[step],
            cwd=project,
            creationflags=native.NO_WINDOW_CREATIONFLAGS,
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
        if run.returncode:
            raise AssertionError(run.stderr)
    return config


class NativeBuildTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="studio tests ")
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve(strict=True)
        self.config = native.Build(
            target="Linux",
            engine=self.folder / "Engine",
            out=self.folder / "New release",
            blender="blender",
        )

    def test_sibling_frontend_and_portable_plan_including_spaces(self):
        for target in ("Mac", "Linux"):
            with self.subTest(target=target):
                job = replace(self.config, target=target, jobs=2)
                plan = job.plan()
                self.assertEqual(native.ROOT.parent / "dodaios/ui/web/frontend", job.frontend)
                self.assertIn(str(job.frontend), plan["desktop"])
                self.assertEqual(plan["export"][-len(native.ART) :], native.ART)
                self.assertEqual(plan["kestrel"][-1], "Art/kestrel_check.py")
                self.assertIn(str(job.scripts / target / "Build.sh"), plan["editor"])
                self.assertIn(target, plan["editor"])
                self.assertIn("-MaxParallelActions=2", plan["editor"])
                self.assertEqual(plan["relief"][-1], "Tools/relief.py")
                self.assertEqual(plan["architecture"][0], str(job.editor))
                self.assertIn("-run=CanopyBake", plan["architecture"])
                self.assertLess(list(plan).index("relief"), list(plan).index("architecture"))
                self.assertLess(list(plan).index("architecture"), list(plan).index("cook"))
                self.assertIn(str(job.scripts / "RunUAT.sh"), plan["cook"])
                self.assertIn(f"-platform={target}", plan["cook"])
                self.assertIn(f"-archivedirectory={job.out / 'Game'}", plan["cook"])
                self.assertIn("-map=/Engine/Maps/Entry", plan["cook"])
                package = plan["package"]
                index = package.index(f"--{target.lower()}")
                self.assertEqual(package[index + 1], str(job.out / "Game"))
                self.assertIn("--portable", package)
                self.assertIn("--portable", plan["verify"])
                self.assertEqual(list(plan)[-4:], ["cook", "package", "verify", "freeze"])
                self.assertIn("Tools/freeze_unix.py", plan["freeze"])
                self.assertIn("--installer", plan["freeze"])
                self.assertIn(str(job.out / "Release"), plan["freeze"])
                self.assertIn(str(job.out / "launcher.json"), plan["freeze"])
                source_only = replace(job, source_station_only=True).plan()
                self.assertNotIn("freeze", source_only)
                self.assertEqual(source_only["verify"], plan["verify"])
                self.assertFalse(job.out.exists())

    def test_commandlet_uses_the_host_binary_and_is_opt_in_for_checked_in_materials(self):
        for target, commandlet in (
            ("Mac", "Mac/UnrealEditor.app/Contents/MacOS/UnrealEditor"),
            ("Linux", "Linux/UnrealEditor"),
        ):
            job = replace(self.config, target=target)
            self.assertNotIn("materials", job.plan())
            regenerate = replace(job, regenerate=True).plan()["materials"]
            self.assertEqual(regenerate[0], str(job.engine / "Binaries" / commandlet))
            self.assertIn("-NullRHI", regenerate)
            self.assertIn(f"-script={job.root / 'Tools/surfaces.py'}", regenerate)
        reuse = replace(self.config, skip_art=True).plan()
        self.assertNotIn("export", reuse)
        self.assertNotIn("contact", reuse)
        self.assertNotIn("kestrel", reuse)
        self.assertIn("Tools/airspace.py", reuse["airspace"])
        self.assertLess(list(reuse).index("airspace"), list(reuse).index("geometry"))
        self.assertTrue({"Airframe", "Vapor"}.issubset(native.MATERIALS))
        self.assertIn("geometry", reuse)
        self.assertIn("Tools/jointcheck.py", reuse["joints"])

    def test_windows_uses_existing_installer_driver(self):
        job = replace(self.config, target="Win64", skip_art=True, regenerate=True)
        command = job.plan()["windows"]
        self.assertEqual(command[command.index("-File") + 1], str(job.root / "Tools/Build.ps1"))
        self.assertEqual(command[command.index("-Frontend") + 1], str(job.frontend))
        self.assertIn("-SkipArt", command)
        self.assertIn("-RegenerateMaterials", command)
        self.assertNotIn("--portable", command)

    def test_plan_is_read_only_even_on_a_foreign_host(self):
        output = io.StringIO()
        with redirect_stdout(output):
            native.main(
                [
                    "--target",
                    "Mac",
                    "--engine",
                    str(self.config.engine),
                    "--out",
                    str(self.config.out),
                    "--plan",
                ]
            )
        self.assertIn("-platform=Mac", json.loads(output.getvalue())["cook"])
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_planned_cli_packages_and_checks_both_native_layouts(self):
        # Exercise the real child processes with synthetic cooks, without
        # starting Unreal or putting fixtures in the working tree.
        for target in ("Mac", "Linux"):
            with self.subTest(target=target):
                work = self.folder / target
                config = portable_fixture(work, target)
                report = json.loads((config.out / "verification.json").read_text(encoding="utf-8"))
                self.assertEqual(report["platform"], target)
                self.assertEqual(report["version"], config.version)
                self.assertEqual(len(report["scene"]), len(native.ART))
                self.assertIn("EpicWebHelper", report["display_runtime"])

    def test_cross_build_is_rejected_before_starting_any_process(self):
        target = "Mac" if sys.platform != "darwin" else "Linux"
        with self.assertRaisesRegex(ValueError, "native build host"):
            native.execute(replace(self.config, target=target))
        self.assertFalse(self.config.out.exists())

    def test_engine_descriptor_must_support_all_runtime_modules(self):
        descriptor = self.config.engine / "Plugins/Media/PixelStreaming2/PixelStreaming2.uplugin"
        descriptor.parent.mkdir(parents=True)
        rows = [
            {"Name": name, "PlatformAllowList": ["Mac", "Linux", "Win64"]}
            for name in ("PixelStreaming2", "PixelStreaming2Core", "PixelStreaming2RTC")
        ]

        def save():
            descriptor.write_text(json.dumps({"Modules": rows}), encoding="utf-8-sig")

        save()
        native.verify_plugins(self.config.engine, "Linux")
        rows[-1]["PlatformDenyList"] = ["Linux"]
        save()
        with self.assertRaisesRegex(ValueError, "PixelStreaming2RTC"):
            native.verify_plugins(self.config.engine, "Linux")
        rows.pop()
        save()
        with self.assertRaisesRegex(ValueError, "PixelStreaming2RTC"):
            native.verify_plugins(self.config.engine, "Mac")

    def test_wrong_version_and_unknown_architectures_fail_preflight(self):
        job = replace(self.config, target=native.HOSTS.get(sys.platform, "Linux"))
        version = job.engine / "Build/Build.version"
        version.parent.mkdir(parents=True)
        version.write_text('{"MajorVersion":5,"MinorVersion":8}', encoding="utf-8")
        with patch.object(native, "machine_type", return_value="x86_64"):
            with self.assertRaisesRegex(ValueError, "Unreal Engine 5.9"):
                job.check()
        with patch.object(native, "machine_type", return_value="unsupported"):
            with self.assertRaisesRegex(ValueError, "architecture"):
                job.check()

    def test_scene_guard_rejects_missing_or_foreign_exports(self):
        scene = self.folder / "Scene"
        native.verify_scene(scene, complete=False)
        with self.assertRaisesRegex(ValueError, "Missing Blender exports"):
            native.verify_scene(scene, complete=True)
        scene.mkdir()
        self.assertEqual(len(set(native.ART)), 25)
        self.assertIn("kestrel", native.ART)
        for part in native.ART:
            (scene / f"{part}.cny").touch()
        native.verify_scene(scene, complete=True)
        (scene / "kestrel.cny").unlink()
        with self.assertRaisesRegex(ValueError, "Missing Blender exports"):
            native.verify_scene(scene, complete=True)
        (scene / "kestrel.cny").touch()
        (scene / "private.cny").touch()
        with self.assertRaisesRegex(ValueError, "Unexpected scene input"):
            native.verify_scene(scene, complete=False)

    def test_zero_exit_with_replaced_material_is_a_failed_cook(self):
        log = self.folder / "cook.log"
        for message in (
            "Default Material will be used in game",
            "Failed to compile Material",
            "/Generated/Material.ush:29 error: invalid texture",
        ):
            log.write_text(f"{message}\nBUILD SUCCESSFUL\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "shader"):
                native.verify_cook(log)
        log.write_text("Build interrupted\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Unconfirmed"):
            native.verify_cook(log)
        log.write_text("BUILD SUCCESSFUL\n", encoding="utf-8")
        native.verify_cook(log)

    def test_driver_runs_a_real_child_and_stops_before_packaging_on_failure(self):
        # Use a harmless interpreter as the build tool. A silent cook failure
        # must block all subsequent package actions even after an exit code of 0.
        for index, (script, error) in enumerate(
            (
                ("print('Failed to compile Material'); print('BUILD SUCCESSFUL')", ValueError),
                ("raise SystemExit(4)", subprocess.CalledProcessError),
            )
        ):
            job = replace(self.config, out=self.folder / str(index))
            plan = {
                "cook": [sys.executable, "-B", "-c", script],
                "verify": [sys.executable, "-B", "-c", "print('unexpected')"],
            }
            with (
                patch.object(native.Build, "check"),
                patch.object(native.Build, "plan", return_value=plan),
            ):
                with self.assertRaises(error):
                    native.execute(job)
            self.assertTrue((job.out / "cook.log").is_file())
            self.assertFalse((job.out / "verify.log").exists())
