"""Supervise the optional native game while a viewer is attached."""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

from station.installer import Installer, release_is_bound

log = logging.getLogger(__name__)
NO_WINDOW_CREATIONFLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# A person waits for this picture. Builds and renders in the background can wait.
INTERACTIVE = getattr(subprocess, "ABOVE_NORMAL_PRIORITY_CLASS", 0)
DIMENSIONS = {"4k": (3840, 2160), "1440": (2560, 1440), "1080": (1920, 1080)}
PROFILES = {
    "eco": ("1080", 30),
    "balanced": ("1440", 60),
    "ultra": ("4k", 60),
    "cinematic": ("4k", 30),
}


def prefer_graphics(pid: int) -> bool:
    """Rank the game one step above other programs on a busy Windows graphics card."""
    import ctypes

    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel.OpenProcess(0x0200, False, pid))  # PROCESS_SET_INFORMATION
    if not handle:
        return False
    # D3DKMT_SCHEDULINGPRIORITYCLASS_ABOVE_NORMAL needs no privilege.
    status = ctypes.windll.gdi32.D3DKMTSetProcessSchedulingPriorityClass(handle, 3)
    kernel.CloseHandle(handle)
    return status == 0


def ample_memory() -> bool:
    """Tell whether a parked game can stay without pressing other programs."""
    gib = 1024**3
    if sys.platform == "win32":
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [
                ("size", ctypes.c_uint32),
                ("load", ctypes.c_uint32),
                *((name, ctypes.c_uint64) for name in ("total", "free", "commit", "commit_free")),
                *((name, ctypes.c_uint64) for name in ("space", "space_free", "extended")),
            ]

        status = Status(size=ctypes.sizeof(Status))
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return False
        return status.free > 5 * gib and status.commit_free > 8 * gib
    try:
        text = Path("/proc/meminfo").read_text(encoding="ascii")
    except OSError:
        return False  # macOS has no equivalent file. It keeps the short wait.
    free = next((x for x in text.splitlines() if x.startswith("MemAvailable:")), "MemAvailable: 0")
    return int(free.split()[1]) * 1024 > 5 * gib


def renderer_environment() -> dict[str, str] | None:
    """Keep PyInstaller's private Linux libraries out of Unreal and EpicWebHelper."""
    if sys.platform != "linux" or not getattr(sys, "frozen", False):
        return None
    env = os.environ.copy()
    original = env.pop("LD_LIBRARY_PATH_ORIG", "")
    if original:
        env["LD_LIBRARY_PATH"] = original
    else:
        env.pop("LD_LIBRARY_PATH", None)
    return env


def bundled_package() -> Path | None:
    """Keep the read-only Unix release separate from per-user exhibits and saves."""
    if sys.platform not in {"darwin", "linux"} or not release_is_bound():
        return None
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parents[1] / "Canopy.zip"
    # Release/Canopy/Canopy or Release/Canopy.app/Contents/MacOS/Canopy.
    program = Path(sys.executable).resolve()
    release = program.parents[3 if sys.platform == "darwin" else 1]
    return release / "Station" / "Canopy.zip"


class Game:
    def __init__(self, args, link):
        self.args = args
        self.link = link
        self.installer = Installer(args.base, package=bundled_package())
        self.staging = bool(args.editor or args.game)
        self.state = "idle"
        self.process = None
        self.lock = asyncio.Lock()
        self.stopping = False
        self.tried = False
        self.unverified = False
        self.unranked = False
        self.resolution = args.quality
        self.graphics = "ultra" if self.resolution == "4k" else "balanced"
        self.software_profile = False
        self.zone = 0
        self.launched = 0.0
        self.logs = args.base / "Logs"
        self.logs.mkdir(exist_ok=True, parents=True)
        self.last = self.logs / "Theatre.log"

    @property
    def alive(self):
        return self.process is not None and self.process.returncode is None

    def status(self):
        if self.staging:
            return dict(
                version="0.6.4-dev",
                phase="installed",
                installed=True,
                progress=100,
                total=0,
                error="",
                bytes=0,
                package_bytes=0,
            )
        return self.installer.status()

    def arguments(self):
        if self.args.editor:
            executable = [str(self.args.editor), str(self.args.project), "-game"]
        else:
            executable = [str(self.args.game or self.installer.exe)]
        scene = self.args.scene if self.staging else self.installer.scene
        width, height = DIMENSIONS[self.resolution]
        # This stream never leaves the machine. Fast camera moves over a forest
        # at native UHD need more data than a stationary close-up of a desk.
        cinematic = self.graphics == "cinematic" and not self.software_profile
        floor, initial, ceiling = {
            "4k": (26, 78, 124) if cinematic else (26, 58, 92),
            "1440": (28, 54, 95),
            "1080": (14, 33, 54),
        }[self.resolution]
        # A receiver advertising only software-compatible VP codecs needs
        # less encoder pressure. Keep the requested render dimensions and
        # limit only the video stream, not the simulation step or user input.
        if self.software_profile:
            floor, initial, ceiling = {
                "4k": (4, 16, 34),
                "1440": (3, 10, 23),
                "1080": (2, 7, 16),
            }[self.resolution]
        return [
            *executable,
            "-RenderOffscreen",
            "-ForceRes",
            "-windowed",
            f"-ResX={width}",
            f"-ResY={height}",
            f"-CanopyGraphics={self.graphics}",
            "-unattended",
            "-NoLiveCoding",
            "-NoSound",
            "-nosplash",
            "-nop4",
            "-NoScreenMessages",
            "-nosourcecontrol",
            "-NoVSync",
            "-NoCrashDialog",
            "-nogpucrashdebugging",
            "-NoLoadingScreen",
            "-NoMessaging",
            "-NoAnalytics",
            "-PixelStreamingConnectionURL=ws://127.0.0.1:"
            + str(self.args.port)
            + "/engine/"
            + self.link.nonce,
            "-PixelStreamingEncoderCodec=H264",
            # On D3D12 the first frame after a restart can fault in the
            # transient heap while the base pass and TSR overlap. Use pooled
            # targets and only run independent TSR work asynchronously.
            *(
                [
                    "-ForceDPCVars=r.TSR.AsyncCompute=1,r.RDG.TransientAllocator=0",
                    # Keep NVENC on CUDA interop to bound private commit.
                    "-AVCodecs.NvEnc.D3D12UsesCUDA=true",
                ]
                if self.installer.platform == "Windows"
                else []
            ),
            "-PixelStreamingWebRTCFps=" + ("30" if self.software_profile else "60"),
            "-PixelStreamingWebRTCNegotiateCodecs=true",
            "-PixelStreamingWebRTCDisableReceiveVideo=true",
            # Only the slow-camera profile trades encode latency for detail.
            "-PixelStreamingEncoderQualityPreset=" + ("HighQuality" if cinematic else "Default"),
            f"-PixelStreamingWebRTCMinBitrate={floor * 1_000_000}",
            f"-PixelStreamingWebRTCMaxBitrate={ceiling * 1_000_000}",
            f"-PixelStreamingWebRTCStartBitrate={initial * 1_000_000}",
            "-PixelStreamingWebRTCDisableReceiveAudio=true",
            "-PixelStreamingWebRTCDisableTransmitAudio=true",
            "-PixelStreamingUseMediaCapture=false",
            f"-CanopyMap={self.zone}",
            f"-CanopyRoot={scene}",
            f"-CanopyPort={self.link.port}",
            f"-CanopyNonce={self.link.nonce}",
            f"-CanopyObjects={self.args.base / 'Models'}",
            f"-CanopyPrints={self.args.base / 'Prints'}",
            *(
                [f"-CanopyCaptures={self.args.captures}"]
                if getattr(self.args, "captures", None)
                else []
            ),
            f"-abslog={self.last}",
        ]

    async def verify(self):
        self.unverified = False
        if await asyncio.to_thread(self.installer.verify):
            return True
        changed = self.installer.status().get("error") == "runtime_changed"
        self.state = "damaged" if changed else "missing"
        return False

    async def verify_running(self):
        """Hash the files of a game that started on its recorded state."""
        if not await self.verify():
            log.error("The installed game changed. Stopping it")
            await self.stop()
            self.state = "damaged"

    async def launch(self):
        async with self.lock:
            if self.alive or self.stopping:
                return
            self.state = "verifying"
            self.tried = True
            # An unchanged installation starts at once. Its full check follows as
            # soon as the scene is open, when nobody waits for the disk.
            self.unverified = not self.staging and await asyncio.to_thread(
                self.installer.recognized
            )
            if not (self.staging or self.unverified or await self.verify()):
                return
            try:
                await self.link.reopen()
            except OSError as err:
                self.state = "error"
                log.error("Cannot initialize local controls: %s", type(err).__name__)
                return
            self.state = "loading"
            self.launched = time.monotonic()
            args = self.arguments()
            try:
                self.process = await asyncio.create_subprocess_exec(
                    *args,
                    cwd=str(Path(args[0]).parent),
                    env=renderer_environment(),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=NO_WINDOW_CREATIONFLAGS | INTERACTIVE,
                )
                self.unranked = sys.platform == "win32"
                log.info("Opened renderer PID %d (%s)", self.process.pid, self.resolution)
            except OSError as err:
                self.state = "error"
                log.error("Cannot start renderer: %s", type(err).__name__)

    async def stop(self):
        self.stopping = True
        try:
            async with self.lock:
                if self.alive:
                    self.state = "closing"
                    self.link.send({"type": "quit"})
                    self.link.reset()
                    try:
                        await asyncio.wait_for(self.process.wait(), timeout=30.0)
                    except TimeoutError:
                        if self.alive:
                            log.warning("Stopping our unresponsive renderer")
                            self.process.terminate()
                            await self.process.wait()
                self.process = None
                self.link.reset()
                self.state = "idle"
                self.tried = False
        finally:
            self.stopping = False

    def tick(self):
        if self.process is not None and not self.alive and not self.stopping:
            log.error("Renderer exited with %s", self.process.returncode)
            self.state = "error"
            self.process = None
            self.link.reset()
        if self.unranked and self.alive:
            # Windows refuses this in the first moments of a process.
            waited = time.monotonic() - self.launched
            self.unranked = waited < 20 and not prefer_graphics(self.process.pid)
        if self.alive and not self.stopping and self.link.peer:
            self.link.send({"type": "heartbeat"})
