# Rebuild the independent Windows release without changing the desktop.
[CmdletBinding()]
param(
    [string]$Engine = "$HOME\Epic Games\UE_5.9\Engine",
    [string]$Blender = "$env:ProgramFiles\Blender Foundation\Blender 5.0\blender.exe",
    [string]$Python = "python",
    [string]$Frontend = $env:DODAIOS_FRONTEND,
    [string]$Output = "",
    [string]$Version = "0.6.3",
    [int]$Parallel = 3,
    [switch]$SkipArt,
    [switch]$RegenerateMaterials,
    [switch]$SkipPackage
)
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
if (!$Frontend) { $Frontend = Join-Path (Split-Path -Parent $Root) 'dodaios\ui\web\frontend' }
$Frontend = (Resolve-Path -LiteralPath $Frontend).Path
$Project = Join-Path $Root 'Canopy.uproject'
$Data = Join-Path $Root 'Saved\Scene'
$Engine = (Resolve-Path -LiteralPath $Engine).Path
if (!$Output) { $Output = Join-Path $Root ('Out\Build-' + (Get-Date -Format 'yyyyMMdd-HHmmss')) }
$Output = [IO.Path]::GetFullPath($Output)
if (Test-Path -LiteralPath $Output) { throw 'A new output path is required.' }
[IO.Directory]::CreateDirectory($Output) | Out-Null
$Art = @('campus','garden','stations','robots','robots_far','forest','redwood','cedars','cedars_mid','trail','circuit','loft','harbor','mesa',
    'pitlane','sandstone','tug','kestrel','apex','cage','frame','resin','instruments','archive','review')
$cfg = Get-Content -Raw -LiteralPath (Join-Path $Engine 'Build\Build.version') | ConvertFrom-Json
if ($cfg.MajorVersion -ne 5 -or $cfg.MinorVersion -ne 9) { throw 'This checkout targets Unreal Engine 5.9.' }
if ($Parallel -lt 1 -or $Parallel -gt 32) { throw 'Use 1 through 32 parallel build actions.' }
function Assert-CanopyBuildStep([string]$Name) {
    if ($LASTEXITCODE -ne 0) { throw "$Name failed with exit code $LASTEXITCODE" }
}
Push-Location -LiteralPath $Root
try {
    # Each native invocation below has an explicit nonzero-exit gate. On
    # Windows even version notices may arrive on the native stderr stream.
    $ErrorActionPreference = 'Continue'
    if (!(Test-Path -LiteralPath "$Frontend\node_modules\esbuild")) { throw 'Install the locked Dodaios frontend dependencies before building the studio.' }
    & node "$Root\DeskUI\build.mjs" $Frontend "$Root\Content\Studio\Desk.html" "$Output\Desktop.json"
    Assert-CanopyBuildStep 'Isolated Dodaios display'
    if (!$SkipArt) {
        # Pin the CPU worker count for reproducible distant-rig collapse order.
        & $Blender -b --threads 2 --factory-startup --python-exit-code 1 --python "$Root\Art\weave.py" -- @Art
        Assert-CanopyBuildStep 'Blender export'
        & $Blender -b --factory-startup --python-exit-code 1 --python "$Root\Art\kestrel_check.py"
        Assert-CanopyBuildStep 'Kestrel pivot and door clearance'
        & $Blender -b --factory-startup --python-exit-code 1 --python "$Root\Art\contact.py"
        Assert-CanopyBuildStep 'Interior contact shading'
    }
    foreach ($Part in $Art) {
        if (!(Test-Path -LiteralPath "$Data\$Part.cny" -PathType Leaf)) { throw "Missing $Part.cny" }
    }
    $Unexpected = Get-ChildItem -LiteralPath $Data -File -ErrorAction Stop | Where-Object {
        $_.Extension -ne '.cny' -or $_.BaseName -notin $Art
    }
    if ($Unexpected) { throw 'Unexpected scene files. Move private imports out of Saved/Scene before packaging.' }
    & $Python -B Tools/airspace.py $Data
    Assert-CanopyBuildStep 'Flight clearance maps'
    & $Python -B Tools/meshcheck.py $Data --out "$Output\Geometry"
    Assert-CanopyBuildStep 'Geometry validation'
    & $Python -B Art/cedars_check.py $Data
    Assert-CanopyBuildStep 'Forest crown continuity'
    & $Python -B Tools/jointcheck.py $Data --out "$Output\Joints.json"
    Assert-CanopyBuildStep 'Path, road and bridge joints'
    & $Python -B Art/trail_check.py $Data --out "$Output\Trail.json"
    Assert-CanopyBuildStep 'Street planting continuity'
    & "$Engine\Build\BatchFiles\Build.bat" CanopyEditor Win64 Development "-Project=$Project" -WaitMutex -NoHotReloadFromIDE -NoUBA -NoUBALocal "-MaxParallelActions=$Parallel"
    Assert-CanopyBuildStep 'Editor module'
    if ($RegenerateMaterials -or !(Test-Path "$Root\Content\Surfaces\Vapor.uasset") -or !(Test-Path "$Root\Content\Surfaces\Airframe.uasset") -or !(Test-Path "$Root\Content\Surfaces\Finish.uasset") -or !(Test-Path "$Root\Content\Surfaces\River.uasset")) {
        & "$Engine\Binaries\Win64\UnrealEditor-Cmd.exe" $Project -NoSound -nosplash -nop4 -NullRHI -Unattended -NoLiveCoding -run=pythonscript "-script=$Root\Tools\surfaces.py"
        Assert-CanopyBuildStep 'Procedural material graph generation'
    }
    & $Python -B Tools/relief.py
    Assert-CanopyBuildStep 'Surface detail maps'
    & "$Engine\Binaries\Win64\UnrealEditor-Cmd.exe" $Project -NoSound -nosplash -nop4 -NullRHI -Unattended -NoLiveCoding -run=CanopyBake
    Assert-CanopyBuildStep 'Architectural meshes and surface textures'
    $Cooked = Join-Path $Output 'Game'
    $CookLog = Join-Path $Output 'BuildCookRun.log'
    & "$Engine\Build\BatchFiles\RunUAT.bat" -WaitForUATMutex BuildCookRun "-project=$Project" -noP4 -platform=Win64 -clientconfig=Development -noCompileEditor -utf8output -unattended -build -cook -map=/Engine/Maps/Entry -stage -pak -iostore -archive "-archivedirectory=$Cooked" -nodebuginfo -nocompile -nocompileuat "-ubtargs=-WaitMutex -NoUBA -NoUBALocal -MaxParallelActions=$Parallel" 2>&1 | Tee-Object -FilePath $CookLog
    Assert-CanopyBuildStep 'Windows staging'
    # UE can return 0 after substituting its default material. Treat that
    # result as a broken package even when the archive itself is readable.
    if (!(Test-Path -LiteralPath $CookLog -PathType Leaf) -or
        !(Select-String -Quiet -LiteralPath $CookLog -Pattern 'BUILD SUCCESSFUL') -or
        (Select-String -Quiet -LiteralPath $CookLog -Pattern 'Failed to compile Material|Default Material will be used in game|/Generated/Material.+error:')) {
        throw "Cook incomplete or a shader was replaced. See $CookLog."
    }
    if (!$SkipPackage) {
        & $Python Tools/bundle.py --windows "$Cooked" --scene $Data --version $Version --out "$Output\Release"
        Assert-CanopyBuildStep 'Canopy packaging'
        & $Python -B Tools/verify_release.py "$Output\Release" --out "$Output\verification.json"
        Assert-CanopyBuildStep 'Offline game verification'
    }
    Write-Output "Build complete in $Output"
} finally {
    Pop-Location
}
