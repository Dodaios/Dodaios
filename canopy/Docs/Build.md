# Build Canopy from the Dodaios checkout

The built-in campus ships with the frontend. This guide builds the optional Unreal desktop package. Building Dodaios alone does not require
Unreal Engine or Blender. All commands below start at the Dodaios repository
root and use the local checkout's `dodaios/ui/web/frontend` unless explicitly
overridden with `--frontend` or `DODAIOS_FRONTEND`.

## Check automatic entry

Select the tree in the desktop sidebar. Canopy opens in an independent
window and prefers a different available display. Selecting the tree again
should focus that same window without restarting the camera or the stream.
Select **Unreal** in the campus header. The installed 0.5.9 player enters the campus once and keeps the loading
art visible until the chosen district, first frame and initial workstation
paint are ready. If the workstation renderer stalls, the scene can still
open after a 16-second wait for its first paint.
Returning to the menu stays there. Installation and repair require a click.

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
| Linux x64 | Linux | `Game/Linux` | `Release/Canopy/Canopy` and station archive |
| macOS, Intel or Apple silicon | Mac | `Game/Mac` | `Release/Canopy.app` and station archive |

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

The Unix launcher build requires PyInstaller 6 and Pillow. Linux also needs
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
contact shading, audits geometry and compiles the Unreal editor module.
Run one build per checkout at a time because the desktop document, scenes,
materials and Unreal intermediates are shared within that checkout.
`--skip-art` requires all 24 existing exports in `canopy/Saved/Scene`.
Keep all other files out of this directory. The opt-in
`--regenerate-materials` rebuilds the material assets in the working tree.

## Check the result

The native Unix build calls Unreal AutomationTool to build, cook, stage and
archive the game. A failed stage or a shader substitution stops packaging.
Review the per-stage logs in the chosen output directory. The bundle tool
creates a station with a platform-specific archive and a matching inventory.
The verification report is `verification.json`. It checks the package against
the source, including the Chromium display runtime and all scene libraries.

## Run a Unix release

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
portable build does not provide developer signing, notarization or an
operating-system installer. Distribution requires separate release validation.

The automated tests use synthetic Mach-O and ELF inputs to exercise package
creation, manifest checks and failures. The tests never execute those inputs.
A real editor build, launch, display and streaming test on each target remains
necessary for native release qualification.

```sh
cd canopy
python -B -m unittest Tests.test_native_build Tests.test_native_runtime Tests.test_freeze_unix
CANOPY_FREEZE_TEST=1 python -B -m unittest Tests.test_freeze_unix.NativeSmokeTests
```

The opt-in test runs on a native Linux or macOS builder. It launches the
source station and a real frozen station with isolated homes and ephemeral
loopback ports. It compares all ten served files, checks origin rejection,
restarts after a manifest change and confirms that the game remains idle.

## Refresh the built-in Blender models

The WebGL assets come from the same four assemblies as the editable masters.
Use Python with bpy 5.0.1 and gltfpack 1.3. From the repository root, create
an empty staging directory. Run each site in a fresh process, starting with
redwood, which also emits the shared layers.

```sh
out=dodaios/ui/web/frontend/src/assets/canopy
stage=$(mktemp -d)
for site in redwood circuit harbor mesa; do
  python canopy/Art/web_master.py "$site" "$stage"
done
for model in "$stage"/*.gltf; do
  gltfpack -i "$model" -o "$out/$(basename "$model" .gltf).glb" -cc -ce ext -vp 16 -mi
done
cp "$stage"/*.json "$out/"
```

The exporter uses the evaluated geometry and material colors from
`Art/weave.py`, converts the camera coordinates to Y-up and excludes the
hidden robot template. The port has its own building and walking poses.
Keep the JSON manifests and compressed meshes together. Run the browser
check in `canopy/GUIDE.md` after refreshing them.
