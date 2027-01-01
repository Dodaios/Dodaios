# Build Canopy from the Dodaios checkout

Canopy is an optional desktop package. Building Dodaios alone does not require
Unreal Engine or Blender. All commands below start at the Dodaios repository
root and use the local checkout's `dodaios/ui/web/frontend` unless explicitly
overridden with `--frontend` or `DODAIOS_FRONTEND`.

## Check automatic entry

Select the tree in the desktop sidebar. Canopy opens in an independent
window and prefers a different available display. Selecting the tree again
should focus that same window without restarting the camera or the stream.
The installed player enters the campus once and keeps the loading art
visible until the chosen district and its first frames are ready. The
displays at the desks turn on a moment later.
Returning to the menu stays there. Installation and repair require a click. An older
installation is updated when the campus opens.

For a direct browser check, use `http://localhost:7820/?join=1` with a
running station. Use `?join=0` to inspect the menu or change quality before
starting. Temporary review ports can read only the local readiness response
and open the verified player in their existing secondary window. They cannot
embed it or read session data. Versions before 0.5.6 keep their own start
menu until upgraded. The illustration ships only with the player.

For large HTML and OBJ writes, the station checks the event's storage
reference against the chat database. It can read a complete body up to
180,000 UTF-8 bytes from the local compressed chat store. It checks the
digest, length and preview before applying the normal document filters.
An incomplete or unverified excerpt cannot be transferred as a finished file.

## Keep the opening short

A person waits for every step between the click and the open campus. Keep
these rules when you change one of them.

- The click starts the station and the window at the same time. The station
  starts the game before the window connects (`CANOPY_ARRIVAL`).
- The station recognizes an unchanged installation by the identity, size and
  times of its files. The full hash of every file follows 25 seconds later.
  A mismatch stops the game and asks for a repair. A changed, moved or
  new installation is hashed before its first start.
- `Draft.cpp` reads the scene libraries on worker threads while the engine
  starts. It fills the render buffers directly. Do not build a mesh
  description at run time and do not add a library load to the game thread.
- The engine ticks before the first district exists, so the video connects in
  the meantime. The browser of the desk displays starts after the first picture.
- A district is read when somebody travels there. It takes well under a second.
- The project lists its engine plugins. Every other plugin costs start time.
- Without a viewer the scene draws nothing. It stays ready for 30 minutes when
  the computer has ample memory, else it closes after 98 seconds.

Measure before and after a change under the same load.

```sh
cd canopy
python -B -m Tools.opening --game <Canopy executable> --runs 3 --again 5
```

`open` is the full wait. `station`, `engine` and `scene` show where it goes.
`again` is a return to the parked campus.

## A merged change needs a package

The campus a person opens is the installed package, never the checkout. After
a change to the game, its scenes or its player, build the package, update the
pins in `canopy_download.py` and `canopy_start.py` and stage the setup under
`Packages/Canopy/<sha256>` in the local Dodaios folder. Opening the campus
compares the installed package with the pin. An older one is replaced first,
including its game, and the window says so. Without a staged package it opens
the installed version and says that a newer one exists.

## Editable Blender workspaces

Run `python canopy/Tools/restore_masters.py` from the repository root.
It assembles the four local workspaces from the checked-in geometry sources
and keeps existing files under `canopy/Art/Masters`. Use `--site Redwood`
for a single district or `--out <new-directory>` to compare a clean rebuild
with local edits. No second checkout, render farm or network access is needed.
The Unreal build consumes the same procedural sources directly.

## Native targets

| Build host | Unreal target | Staged game folder | Output |
| --- | --- | --- | --- |
| Windows x64 | Win64 | `Game/Windows` | `Release/Canopy-Setup.exe` and station |
| Linux x64 | Linux | `Game/Linux` | `Release/Canopy.deb` and portable station |
| macOS, Intel or Apple silicon | Mac | `Game/Mac` | `Release/Canopy.pkg` and portable station |

Build on the target operating system. The Mac executable must contain the
architecture of the destination Mac. A Mac plan does not request a universal
binary. The Unreal 5.9 Pixel Streaming 2 plugin descriptor excludes Win64
ARM64 and does not list Linux ARM64. The driver rejects those build hosts.
The server can run without opening a browser, while rendering still requires
a suitable graphics device, drivers and encoding support.

## Prepare a build host

Use Python 3.11 or later in an isolated environment, the Node version required
by the Dodaios frontend, Blender 5.0 and Unreal Engine 5.9 with its native
editor and C++ toolchain. A source build needs a built editor, build tools
and shader compiler. Use the platform SDK expected by that engine. Consult
Epic's [build operations](https://dev.epicgames.com/documentation/en-us/unreal-engine/build-operations-cooking-packaging-deploying-and-running-projects-in-unreal-engine)
and [Linux development quickstart](https://dev.epicgames.com/documentation/unreal-engine/linux-development-quickstart-for-unreal-engine)
when preparing the native build machine.

The Unix launcher build requires PyInstaller 6 and Pillow. The system package
uses `pkgbuild` on macOS and `dpkg-deb` on Linux. Linux also needs
`binutils` on the build host. Build on a Linux distribution compatible with
the minimum glibc version of the intended release.

```sh
python -m pip install -r canopy/requirements.txt
npm ci --prefix dodaios/ui/web/frontend
```

For the Windows x64 release builder using Python 3.11, add
`-c canopy/requirements-win64.lock` to the Python install command.
These constraints describe the direct build inputs used for 0.5.9.
The host verifies both the resulting installer and the active station separately.
Retain the per-platform notice review alongside the archived game before release.

Set `--engine` to the **Engine** directory containing `Build/Build.version`.
The driver takes a fresh output directory for each build. Use `--plan` to
print the exact argument vectors for a target without writing files or
invoking tools. Use `--check` to validate the current host's paths, architecture,
engine version, required plugin modules and scene inputs without compiling.
Neither check establishes successful rendering.

```sh
# Inspect either plan on any development host.
python canopy/Tools/build_native.py --target Linux --engine /opt/UE_5.9/Engine --out canopy/Out/Linux --plan
python canopy/Tools/build_native.py --target Mac --engine "/Users/Shared/Epic Games/UE_5.9/Engine" --out canopy/Out/Mac --plan
```

Run the following command on Linux with `blender` on PATH.

```sh
python canopy/Tools/build_native.py --engine /opt/UE_5.9/Engine --out canopy/Out/Linux
```

On macOS the default Blender path is `/Applications/Blender.app/Contents/MacOS/Blender`.

```sh
python canopy/Tools/build_native.py --engine "/Users/Shared/Epic Games/UE_5.9/Engine" --out canopy/Out/Mac
```

On Windows the driver calls the existing `canopy/Tools/Build.ps1` with
the same active Python interpreter. Direct PowerShell invocations remain supported.

```powershell
python canopy/Tools/build_native.py --engine "$HOME\Epic Games\UE_5.9\Engine" --out canopy/Out/Windows
```

Use `--parallel N` to limit native compilation to 1–32 actions. Override
Blender with `--blender /absolute/path/to/blender`. The normal build generates
the offline monitor document, exports the 24 geometry libraries, applies
contact shading, audits geometry and every path, road and bridge joint, and
compiles the Unreal editor module.
Run one build per checkout at a time because the desktop document, scenes,
materials and Unreal intermediates are shared within that checkout.
`--skip-art` requires all 24 existing exports in `canopy/Saved/Scene`.
Keep all other files out of this directory. The opt-in
`--regenerate-materials` rebuilds the material assets in the working tree.

Every native build runs `Tools/relief.py` and the editor's `CanopyBake`
commandlet before cooking. The first generates a 4096² timber field and a
2048² mineral field in `Intermediate/Relief`. The latter builds their linear
texture assets with mipmaps and prepares static architectural meshes from
the audited scene libraries. The cook includes the generated assets under
`Content/Build`. Keep that directory local. Never substitute assets prepared
from a different scene. Only the small material graphs under `Content/Surfaces`
are tracked in source control.

The shared mesh reader supplies the same normals, vertex pigments and two
material channels to the runtime and the editor. The first UV pair contains
roughness and metal content. The second holds a material identifier and
emission or survey data. Nanite simplification must preserve those discrete
values. Large opaque hall parts qualify by extent as well as triangle count.
Even a low-polygon eave can span the 20.48 m near shadow radius. Glass,
foliage levels, moving parts, screens and submitted objects stay on their
existing paths. The floor bake excludes the guide and freight templates.
Their final positions are determined during play.

For a graphics comparison, launch a staging station with a generated rehearsal
profile. Pause the world, fix the time and camera, and compare the native PNG
with the decoded frame at identical dimensions. Check moving cameras separately.
Inspect the renderer log for `Canopy graphics` and the counts of prebuilt meshes,
and verify the chosen profile on both sides of a district change. Use
`Tools/native_stillness.py` to investigate repeated changes at rest. In
Cinematic, include both `platform` and `glass`. A direct cut from the path
to the workshop can stress the shadow cache more than a smooth camera move.

## Check the result

The native Unix build calls Unreal AutomationTool to build, cook, stage and
archive the game. A failed stage or a shader substitution stops packaging.
Review the per-stage logs in the chosen output directory. The bundle tool
creates a station with a platform-specific archive and a matching inventory.
The verification report is `verification.json`. It checks the package against
the source, including the Chromium display runtime and all scene libraries.

## Run a Unix release

Open the native package in the system installer. It installs the read-only
station in `/Library/Dodaios/Canopy` on macOS or `/opt/dodaios/canopy` on
Debian-based Linux. The system installer manages ownership. No install script
runs the game. Dodaios checks the protected receipt, frozen application,
libraries, links and game manifest before launching it with no browser window.
The station checks the archive against the embedded release identity. The
detached desktop player can start it once, while an ordinary browser can
only join a running station. A missing or changed station needs a reinstall.
The Windows offline installer button is specific to the Windows package.

### Portable copy

The default build creates a self-contained station with
[PyInstaller](https://pyinstaller.org/en/stable/usage.html). Keep the
`Canopy` directory on Linux or the entire `Canopy.app` bundle on macOS beside
`Station/Canopy.zip` and `Station/package.json`. Preserve file permissions and
internal links. The launcher includes Python, its libraries and all ten
player resources. The game archive is external and the launcher checks its
release binding. `launcher.json` records the launcher and package digests.

Open `Canopy/Canopy` from the Linux file manager or double-click `Canopy.app`
on macOS. Leave the external archive beside the application even after
installation. The station opens the local player in the default browser
on a desktop. The game runtime and user files are written separately under
`~/.local/share/Dodaios/Canopy`. An end user needs neither the checkout nor
a Python installation to launch the frozen station.

For development, `--source-station-only` leaves the verified Unix source
station in place and skips freezing. Use the same Python environment as the
build, change into `Release/Station` and start it without opening a browser.

```sh
cd canopy/Out/Linux/Release/Station  # Use canopy/Out/Mac/Release/Station on macOS.
python -B -m station.server --no-open
```

Open [the local player](http://localhost:7820/) or choose Canopy in Dodaios.
Install the local game and verify that the campus opens, each district loads,
the three monitors display the selected session and the player can exit and
reopen. Check the console and renderer logs as well as the picture. The
build tools produce local test packages. Signing, notarization on macOS and
distribution are separate release steps. Sign the app before recording its
digest and packaging it. A later modification invalidates the receipt.

## Qualify the rendered game on each target

Use the same revision, art inputs, Unreal version and graphics settings on
each native host. Run this from `canopy` with a freshly built, trusted local
output directory. Choose the matching build folder for each host. The test
uses a disposable profile, local port and isolated game installation. It
needs a suitable GPU and a WebRTC browser. Add `--channel chrome` to use an
installed browser with hardware H.264 support.

```sh
python -m pip install --require-hashes --only-binary=:all: -r requirements-qa.lock
python -m playwright install --only-shell chromium
python -m Tools.qualify_native Out/Linux --out Out/Linux/Render
```

Capture Windows first. Copy just its `render.json` to the other builders and
pass `--windows-reference /path/to/render.json` on each comparison run.
Use the same revision and browser codec. Keep the report with each release.
The `compared_to_windows` field is false for an independent capture.

The test waits for the entrance and travel overlays to disappear, pauses
the scene and hides the controls. It checks all nine cooked material
shaders and the workstation paint on each renderer start. It compares
geometry and 144 regions of colour and edge detail to the Windows reference.
This catches broad losses of surface detail even when geometry still has
strong contrast. Small differences from moving objects and GPU rounding
are expected. Check local images for smaller defects and monitor readability.

The test opens the frozen station,
installs the packaged game, exercises pause and resume, visits all four
districts in 4K and changes resolution twice. It then selects Balanced, Eco
and Cinematic in the running player. The final 4K pass repeats the district
tour. In Redwood it switches from the walking camera to the model bench.
In the other districts it follows the race car, train and cable car. Each
camera check requires both the decoded video and the simulation to advance.
The check verifies the profile, rate limit, full-size detail maps where
applicable and the prepared architecture in all four libraries on
Nanite-capable devices. When Lumen runs, every prepared mesh must report
surface cards and a distance field. The check also covers Unreal viewport
dimensions, decoded video dimensions, moving video, visible content and
the workstation paint. If the renderer rejects missing surfaces, check
`Logs/Theatre.log` for the specific surface and active shader platform.
Regenerate a damaged source material with `--regenerate-materials` and
repeat the target cook. A different video resolution cannot repair a missing shader.
Keep screenshots and logs local. A hosted Canopy run checks the package
pipeline and player without graphics hardware. It cannot certify GPU output.

### Rehearse a Kestrel flight

From `canopy`, pass the packaged game executable for the target and the
scene directory from the same build. Use a new output folder for each run.
For example, on Windows run

```sh
python -m Tools.flight_rehearsal --game Out/Windows/Game/Windows/Canopy/Binaries/Win64/Canopy.exe --scene Saved/Scene --channel chrome --out Out/Windows/Flights
```

The rehearsal opens two isolated browser sessions, checks the decoded
resolution and flies with the player controls. Inspect the screenshots
and telemetry for boarding, cabin view, engine startup, tilt transition,
boost, banking, recovery, soft touchdown and handoff to the shuttle.
Use `--quality 1440` or `--quality 1080` for additional runs.

The automated tests use synthetic Mach-O and ELF inputs to exercise package
creation, manifest checks and failures. The tests never execute those inputs.
A real editor build, launch, display and streaming test on each target remains
necessary for native release qualification.

The Windows station uses pooled render targets and limits asynchronous TSR
to passes independent of the current frame. During a resolution change a
fresh D3D12 renderer must present its first frame without a transient heap
fault. Check repeated cold starts as well as district changes. These settings
apply only to the local game process.

```sh
cd canopy
python -B -m unittest Tests.test_native_build Tests.test_native_runtime Tests.test_freeze_unix
CANOPY_FREEZE_TEST=1 python -B -m unittest Tests.test_freeze_unix.NativeSmokeTests
```

The opt-in test runs on a native Linux or macOS builder. It launches the
source station, frozen station and extracted system package with isolated
homes and ephemeral loopback ports. It compares all ten served files, checks origin rejection,
restarts after a manifest change and confirms that the game remains idle.
