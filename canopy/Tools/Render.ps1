# Produce independent editable Blender workspaces and optional Cycles stills.
[CmdletBinding()]
param(
    [string]$Blender = "$env:ProgramFiles\Blender Foundation\Blender 5.0\blender.exe",
    [string]$Output = "",
    [ValidateSet('redwood','circuit','harbor','mesa')]
    [string[]]$Maps = @('redwood','circuit','harbor','mesa'),
    [switch]$Details,
    [switch]$SaveOnly
)
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
if (!$Output) { $Output = Join-Path $Root ('Out\Blender-' + (Get-Date -Format 'yyyyMMdd-HHmmss')) }
$Output = [IO.Path]::GetFullPath($Output)
foreach ($Map in $Maps) {
    $Folder = Join-Path $Output $Map
    if (Test-Path -LiteralPath $Folder) { throw "Use a new render path. $Folder already exists." }
    $Shots = @('hero')
    if ($Details -and !$SaveOnly) {
        $Shots += 'vista'
        if ($Map -eq 'redwood') {
            $Shots += @('map','grove','street','trio','bay0','output','car','proofing','plotter','archive','review')
        }
    }
    $Parameters = @('-b', '--threads', '2', '--factory-startup', '--python-exit-code', '1', '--python',
        "$Root\Art\master.py", '--', '--out', $Folder, '--variant', $Map, '--save', '--camera') + $Shots
    if (!$SaveOnly) { $Parameters += '--render' }
    # Check the process exit code. Windows PowerShell can wrap Blender's
    # informational stderr as a NativeCommandError under redirection.
    $ErrorActionPreference = 'Continue'
    & $Blender @Parameters
    $result = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($result -ne 0) { throw "Blender failed on $Map" }
}
