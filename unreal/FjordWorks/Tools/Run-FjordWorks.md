# Build and stream Fjord Works

Use Unreal Engine 5.9 with its desktop C++ toolchain and a GPU that supports the project's renderer and hardware video encoding. These Windows commands run from the FjordWorks project directory. Set `UE_ENGINE_ROOT` to the directory containing `Engine`. PowerShell 7 can also start a separately built native game on another desktop platform.

## Author the map

```powershell
$engine = (Resolve-Path -LiteralPath $env:UE_ENGINE_ROOT).Path
$project = (Resolve-Path -LiteralPath FjordWorks.uproject).Path
& "$engine/Engine/Build/BatchFiles/Build.bat" FjordWorksEditor Win64 Development "-Project=$project" -WaitMutex
if ($LASTEXITCODE) { throw 'Editor build failed.' }

$author = (Resolve-Path -LiteralPath Content/Python/build_fjord.py).Path
& "$engine/Engine/Binaries/Win64/UnrealEditor-Cmd.exe" $project -run=pythonscript "-script=$author" -unattended -AllowCommandletRendering -stdout -FullStdOutLogOutput
if ($LASTEXITCODE -or !(Test-Path Content/Fjord/Maps/FjordBasin.umap)) { throw 'FjordBasin was not generated.' }
```

The editor prints `FJORD_MAP_AUTHORED /Game/Fjord/Maps/FjordBasin` after generating the level. Packaging uses this same map as the game default.

## Start the local session

Install the Epic signalling package used by the Dodaios player in a local tools directory once. The native 5.9 renderer uses the same WebRTC connection as the 5.7 JavaScript player. [Official Pixel Streaming infrastructure](https://github.com/EpicGamesExt/PixelStreamingInfrastructure/tree/UE5.7)

```powershell
$signals = Join-Path $env:LOCALAPPDATA 'Dodaios/FjordSignals'
npm.cmd install --prefix $signals --ignore-scripts --no-audit --fund=false @epicgames-ps/lib-pixelstreamingsignalling-ue5.7@0.5.1
if ($LASTEXITCODE) { throw 'Signalling dependencies could not be installed.' }

.\Tools\Start-FjordStream.ps1 -Editor "$engine/Engine/Binaries/Win64/UnrealEditor.exe" -SignallingModules $signals
```

Open the factory in the local Dodaios desktop or browser. Unreal renders at 1920 × 1080 by default. Change the frame size using `-Width` and `-Height`. For a cooked build pass `-Game` with the native binary inside the staged project's `Binaries` directory in place of `-Editor`. Press Ctrl+C in the launch terminal to stop the session.

The helper binds the player and streamer signalling sockets to 127.0.0.1 on TCP 8889 and 8888 respectively. It uses Epic's library directly so both binds are explicit. The player accepts the Dodaios origin on port 47821. Use `-PlayerOrigin` for another local development port. Media travels over WebRTC with an empty ICE-server list. A successful signalling handshake verifies the connection endpoint. A rendered frame and a responsive camera in the Dodaios view verify the engine-to-player path.
For a native timing trace, pass `-ProfileRide` when starting the scene. After the shaders are warm, select Summit, Valley and Harbor. Unreal writes a CSV under `Saved/Profiling/CSV` after the camera reaches the harbor. Record the browser playback separately to distinguish rendered frame time from display cadence.
