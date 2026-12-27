"""Build the optional Canopy release on its target desktop, or inspect a plan anywhere."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))

from canopy.station.installer import machine_type  # noqa: E402
from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS  # noqa: E402

FRONTEND = ROOT.parent / "dodaios/ui/web/frontend"
HOSTS = {"win32": "Win64", "darwin": "Mac", "linux": "Linux"}
EDITORS = {
    "Win64": "Win64/UnrealEditor-Cmd.exe",
    "Linux": "Linux/UnrealEditor",
    "Mac": "Mac/UnrealEditor.app/Contents/MacOS/UnrealEditor",
}
ART = (
    "campus garden stations robots robots_far forest redwood cedars cedars_mid trail circuit "
    "loft harbor mesa pitlane sandstone tug kestrel apex cage frame resin instruments "
    "archive review"
).split()
MATERIALS = (
    "Airframe",
    "Display",
    "Finish",
    "Glazing",
    "Pigment",
    "River",
    "Strata",
    "Vapor",
    "Viewport",
)
SHADER_FAILURE = re.compile(
    r"Failed to compile Material|Default Material will be used in game|/Generated/Material.+error:",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Build:
    target: str
    engine: Path
    out: Path
    blender: str
    frontend: Path = FRONTEND
    jobs: int = 3
    skip_art: bool = False
    regenerate: bool = False
    root: Path = ROOT
    source_station_only: bool = False

    @property
    def scene(self) -> Path:
        return self.root / "Saved/Scene"

    @property
    def version(self) -> str:
        return json.loads((self.root / "package.json").read_text(encoding="utf-8"))["version"]

    @property
    def editor(self) -> Path:
        return self.engine / "Binaries" / EDITORS[self.target]

    @property
    def scripts(self) -> Path:
        return self.engine / "Build/BatchFiles"

    def check(self) -> None:
        if self.target != HOSTS.get(sys.platform):
            raise ValueError(f"{self.target} needs a native build host. Use --plan for inspection.")
        machine = machine_type()
        if machine not in {"amd64", "x86_64"} and not (
            self.target == "Mac" and machine in {"arm64", "aarch64"}
        ):
            raise ValueError(f"Unsupported Canopy target architecture: {machine}")
        version = json.loads((self.engine / "Build/Build.version").read_text(encoding="utf-8-sig"))
        if (version["MajorVersion"], version["MinorVersion"]) != (5, 9):
            raise ValueError("This project requires Unreal Engine 5.9")
        verify_plugins(self.engine, self.target)
        if self.out.exists() or self.out.is_symlink():
            raise ValueError("Choose a fresh output directory")
        if not 1 <= self.jobs <= 32:
            raise ValueError("Choose 1 to 32 build actions")
        files = [self.editor, self.root / "Canopy.uproject", self.frontend / "package-lock.json"]
        if self.target == "Win64":
            files.extend([self.scripts / "Build.bat", self.scripts / "RunUAT.bat"])
        else:
            files.extend([self.scripts / self.target / "Build.sh", self.scripts / "RunUAT.sh"])
        for file in files:
            if not file.is_file():
                raise FileNotFoundError(f"Missing native build input: {file}")
        if not (self.frontend / "node_modules/esbuild").is_dir():
            raise ValueError("Install locked dependencies in the Dodaios frontend with npm ci")
        if self.target != "Win64" and not self.source_station_only:
            if importlib.util.find_spec("PyInstaller") is None:
                raise ValueError("Install the native build dependencies in canopy/requirements.txt")
            if self.target == "Linux" and not shutil.which("objdump"):
                raise FileNotFoundError("Linux builds require binutils (objdump)")
            package_tool = "pkgbuild" if self.target == "Mac" else "dpkg-deb"
            if not shutil.which(package_tool):
                raise FileNotFoundError(f"Missing native packaging tool: {package_tool}")
        tools = ["node", "powershell.exe" if self.target == "Win64" else "bash"]
        if not self.skip_art:
            tools.append(self.blender)
        for tool in tools:
            if not shutil.which(tool):
                raise FileNotFoundError(f"Missing build tool: {tool}")
        verify_scene(self.scene, complete=self.skip_art)

    def plan(self) -> dict[str, list[str]]:
        if self.target == "Win64":
            return {"windows": self.windows_command()}
        return self.unix_commands()

    def windows_command(self) -> list[str]:
        return [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(self.root / "Tools/Build.ps1"),
            "-Engine",
            str(self.engine),
            "-Frontend",
            str(self.frontend),
            "-Python",
            sys.executable,
            "-Blender",
            self.blender,
            "-Output",
            str(self.out),
            "-Parallel",
            str(self.jobs),
            "-Version",
            self.version,
            *(["-SkipArt"] if self.skip_art else []),
            *(["-RegenerateMaterials"] if self.regenerate else []),
        ]

    def unix_commands(self) -> dict[str, list[str]]:
        project = str(self.root / "Canopy.uproject")
        game = self.out / "Game"
        scene = str(self.scene)
        python = [sys.executable, "-B"]
        commands = {
            "desktop": [
                "node",
                "DeskUI/build.mjs",
                str(self.frontend),
                "Content/Studio/Desk.html",
                str(self.out / "Desktop.json"),
            ],
        }
        if not self.skip_art:
            blender = [self.blender, "-b", "--factory-startup", "--python-exit-code", "1"]
            commands["export"] = [
                *blender,
                "--threads",
                "2",
                "--python",
                "Art/weave.py",
                "--",
                *ART,
            ]
            commands["kestrel"] = [*blender, "--python", "Art/kestrel_check.py"]
            commands["contact"] = [*blender, "--python", "Art/contact.py"]
        commands["airspace"] = [*python, "Tools/airspace.py", scene]
        commands["geometry"] = [
            *python,
            "Tools/meshcheck.py",
            scene,
            "--out",
            str(self.out / "Geometry"),
        ]
        commands["joints"] = [
            *python,
            "Tools/jointcheck.py",
            scene,
            "--out",
            str(self.out / "Joints.json"),
        ]
        commands["crowns"] = [*python, "Art/cedars_check.py", scene]
        commands["planting"] = [
            *python,
            "Art/trail_check.py",
            scene,
            "--out",
            str(self.out / "Trail.json"),
        ]
        commands["editor"] = [
            "bash",
            str(self.scripts / self.target / "Build.sh"),
            "CanopyEditor",
            self.target,
            "Development",
            f"-Project={project}",
            "-WaitMutex",
            "-NoHotReloadFromIDE",
            "-NoUBA",
            "-NoUBALocal",
            f"-MaxParallelActions={self.jobs}",
        ]
        if self.regenerate or not all(
            (self.root / "Content/Surfaces" / f"{name}.uasset").is_file() for name in MATERIALS
        ):
            commands["materials"] = [
                str(self.editor),
                project,
                "-NoSound",
                "-nosplash",
                "-nop4",
                "-NullRHI",
                "-Unattended",
                "-NoLiveCoding",
                "-run=pythonscript",
                f"-script={self.root / 'Tools/surfaces.py'}",
            ]
        commands["relief"] = [*python, "Tools/relief.py"]
        commands["architecture"] = [
            str(self.editor),
            project,
            "-NoSound",
            "-nosplash",
            "-nop4",
            "-NullRHI",
            "-Unattended",
            "-NoLiveCoding",
            "-run=CanopyBake",
        ]
        commands["cook"] = [
            "bash",
            str(self.scripts / "RunUAT.sh"),
            "BuildCookRun",
            f"-project={project}",
            "-noP4",
            f"-platform={self.target}",
            "-clientconfig=Development",
            "-noCompileEditor",
            "-utf8output",
            "-unattended",
            "-build",
            "-cook",
            "-map=/Engine/Maps/Entry",
            "-stage",
            "-pak",
            "-iostore",
            "-package",
            "-archive",
            f"-archivedirectory={game}",
            "-nodebuginfo",
            f"-ubtargs=-NoUBA -NoUBALocal -MaxParallelActions={self.jobs}",
        ]
        release = str(self.out / "Release")
        commands["package"] = [
            *python,
            "Tools/bundle.py",
            f"--{self.target.lower()}",
            str(game),
            "--scene",
            scene,
            "--version",
            self.version,
            "--out",
            release,
            "--portable",
        ]
        commands["verify"] = [
            *python,
            "Tools/verify_release.py",
            release,
            "--portable",
            "--out",
            str(self.out / "verification.json"),
        ]
        if not self.source_station_only:
            commands["freeze"] = [
                *python,
                "Tools/freeze_unix.py",
                release,
                "--installer",
                "--out",
                str(self.out / "launcher.json"),
            ]
        return commands


def verify_plugins(engine: Path, target: str) -> None:
    descriptor = engine / "Plugins/Media/PixelStreaming2/PixelStreaming2.uplugin"
    modules = json.loads(descriptor.read_text(encoding="utf-8-sig"))["Modules"]
    for name in ("PixelStreaming2", "PixelStreaming2Core", "PixelStreaming2RTC"):
        item = next((entry for entry in modules if entry["Name"] == name), None)
        if (
            not item
            or target in item.get("PlatformDenyList", [])
            or (item.get("PlatformAllowList") and target not in item["PlatformAllowList"])
        ):
            raise ValueError(f"The selected engine does not provide {name} for {target}")


def verify_scene(scene: Path, *, complete: bool) -> None:
    expected = {f"{name}.cny" for name in ART}
    if scene.is_symlink():
        raise ValueError("A linked scene directory cannot be packaged")
    if scene.exists():
        for item in scene.iterdir():
            if item.is_symlink() or not item.is_file() or item.name not in expected:
                raise ValueError(f"Unexpected scene input: {item.name}")
            expected.remove(item.name)
    if complete and expected:
        raise ValueError(f"Missing Blender exports: {', '.join(sorted(expected))}")


def verify_cook(log: Path) -> None:
    success = False
    with log.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if SHADER_FAILURE.search(line):
                raise ValueError(f"A shader was replaced during cook. Review {log}")
            success |= "BUILD SUCCESSFUL" in line
    if not success:
        raise ValueError(f"Unconfirmed Unreal cook. Review {log}")


def execute(config: Build) -> None:
    config.check()
    if config.target == "Win64":
        # The existing Windows entry point owns its output directory and checks.
        # A detached Windows child can have no inherited console streams.
        # Pass real file handles so a packaging error survives the subprocess.
        config.out.parent.mkdir(parents=True, exist_ok=True)
        log = config.out.with_name(config.out.name + ".build.log")
        print(f"Running Windows build ({log})", flush=True)
        with log.open("x", encoding="utf-8") as output:
            subprocess.run(
                config.windows_command(),
                cwd=config.root,
                stdout=output,
                stderr=subprocess.STDOUT,
                check=True,
                encoding="utf-8",
                creationflags=NO_WINDOW_CREATIONFLAGS,
            )
        return
    config.out.mkdir(parents=True, exist_ok=False)
    for name, command in config.plan().items():
        if name in {"geometry", "package"}:
            verify_scene(config.scene, complete=True)
        log = config.out / f"{name}.log"
        print(f"Running {name} ({log})", flush=True)
        with log.open("x", encoding="utf-8") as output:
            subprocess.run(
                command,
                cwd=config.root,
                check=True,
                stdout=output,
                stderr=subprocess.STDOUT,
                encoding="utf-8",
                creationflags=NO_WINDOW_CREATIONFLAGS,
            )
        if name == "cook":
            verify_cook(log)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=tuple(HOSTS.values()), default=HOSTS.get(sys.platform))
    parser.add_argument(
        "--engine", type=Path, required=True, help="Unreal Engine 5.9 Engine folder"
    )
    parser.add_argument("--out", type=Path, required=True, help="A fresh release directory")
    parser.add_argument("--frontend", type=Path, default=os.getenv("DODAIOS_FRONTEND") or FRONTEND)
    parser.add_argument("--blender", help="Path to Blender 5.0 (defaults to the native install)")
    parser.add_argument("--parallel", type=int, default=3, choices=range(1, 33), metavar="N")
    parser.add_argument("--skip-art", action="store_true", help="Reuse all 25 Blender exports")
    parser.add_argument("--regenerate-materials", action="store_true")
    parser.add_argument(
        "--source-station-only",
        action="store_true",
        help="Skip the standalone launcher on Linux or macOS",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true", help="Print argv without executing any tools")
    mode.add_argument("--check", action="store_true", help="Check this host without building")
    args = parser.parse_args(argv)
    if not args.target:
        parser.error("Choose a supported desktop target")
    if args.target == "Win64" and args.source_station_only:
        parser.error("--source-station-only applies to Linux and macOS")
    default = {
        "Mac": "/Applications/Blender.app/Contents/MacOS/Blender",
        "Linux": "blender",
        "Win64": str(
            Path(os.getenv("ProgramFiles", "C:/Program Files"))
            / "Blender Foundation/Blender 5.0/blender.exe"
        ),
    }
    blender = args.blender or default[args.target]
    if args.blender and Path(blender).parent != Path("."):
        blender = str(Path(blender).expanduser().resolve())
    config = Build(
        args.target,
        args.engine.expanduser().resolve(),
        args.out.expanduser().absolute(),
        blender,
        args.frontend.expanduser().resolve(),
        args.parallel,
        args.skip_art,
        args.regenerate_materials,
        source_station_only=args.source_station_only,
    )
    try:
        if args.plan:
            print(json.dumps(config.plan(), indent=2))
        elif args.check:
            config.check()
            print(f"{config.target} build inputs found")
        else:
            execute(config)
            print(f"Build complete in {config.out}")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
