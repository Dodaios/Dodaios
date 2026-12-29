[CmdletBinding(DefaultParameterSetName = 'Editor')]
param(
    [Parameter(ParameterSetName = 'Editor', Mandatory = $true)]
    [string]$Editor,
    [Parameter(ParameterSetName = 'Packaged', Mandatory = $true)]
    [string]$Game,
    [Parameter(Mandatory = $true)]
    [string]$SignallingModules,
    [string]$PlayerOrigin = 'http://127.0.0.1:47821',
    [ValidateRange(640, 7680)][int]$Width = 1920,
    [ValidateRange(360, 4320)][int]$Height = 1080,
    [switch]$ProfileRide
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$project = Join-Path $projectRoot 'FjordWorks.uproject'
$modulesRoot = (Resolve-Path -LiteralPath $SignallingModules).Path
$engineArgs = @()
if ($PSCmdlet.ParameterSetName -eq 'Editor') {
    $executable = (Resolve-Path -LiteralPath $Editor).Path
    $basin = Join-Path $projectRoot 'Content/Fjord/Maps/FjordBasin.umap'
    if (!(Test-Path -LiteralPath $basin -PathType Leaf)) {
        throw 'Build the FjordBasin map before starting the renderer.'
    }
    $engineArgs += @($project, '/Game/Fjord/Maps/FjordBasin', '-game')
} else {
    $executable = (Resolve-Path -LiteralPath $Game).Path
}
$engineArgs += @('-RenderOffscreen', '-AudioMixer', '-Unattended', '-ForceRes', "-ResX=$Width", "-ResY=$Height",
    '-PixelStreamingURL=ws://127.0.0.1:8888')
if ($ProfileRide) { $engineArgs += @('-FjordProfileRide', '-ExecCmds=DisableAllScreenMessages') }
$node = (Get-Command node -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
& $node (Join-Path $PSScriptRoot 'fjord-signalling.cjs') $modulesRoot $PlayerOrigin $executable @engineArgs
exit $LASTEXITCODE
