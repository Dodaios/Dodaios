# WinGet manifests for Dodaios

This folder holds schema `1.12.0` multi-file manifest templates for publishing
`Dodaios.Dodaios` to [`microsoft/winget-pkgs`](https://github.com/microsoft/winget-pkgs).

## Single sources of truth

`scripts/ci/render_winget_manifest.py` reads every release-specific value from
the repository and the published release checksum manifest so the WinGet
package cannot drift from the Inno Setup installer:

| Field | Source |
|---|---|
| `PackageVersion` | `dodaios/__init__.py` (`__version__`) or `--version` |
| `PackageName`, `Publisher`, `PackageUrl`, `MinimumOSVersion`, `Scope`, `Commands` | `packaging/windows/Dodaios.iss` |
| `ProductCode` | `AppGuid` in `packaging/windows/Dodaios.iss` (`{<AppGuid>}_is1`) |
| `InstallerUrl` | Immutable versioned GitHub Release URL (`releases/download/v<version>/Dodaios-Setup-x64.exe`, never `releases/latest/download/...`) |
| `InstallerSha256` | `installers-SHA256SUMS.txt` from the matching GitHub Release |

## Render manifests for a release

Download `installers-SHA256SUMS.txt` from the published GitHub Release and run:

```bash
python scripts/ci/render_winget_manifest.py \
  --version 7.4.0 \
  --checksums installers-SHA256SUMS.txt \
  --out dist/winget/manifests/d/Dodaios/Dodaios/7.4.0
```

Pass `--release-date YYYY-MM-DD` to include `ReleaseDate` in the installer
manifest.

## Validate and submit

On Windows with the Windows Package Manager client installed:

```powershell
winget validate --manifest dist\winget\manifests\d\Dodaios\Dodaios\7.4.0
```

Copy the three rendered YAML files into a fork of `microsoft/winget-pkgs` at
`manifests/d/Dodaios/Dodaios/<version>/` and open a pull request. The first
submission requires accepting the Microsoft CLA in the pull request.

Automated WinGet publishing is intentionally not enabled in GitHub Actions
until a scoped `WINGET_GITHUB_TOKEN` is configured after the initial manual
submission is accepted.

## Code signing note

WinGet checks the installer SHA-256 hash and runs malware scanning during
ingestion, but it does not replace Windows Authenticode code signing for
SmartScreen or Smart App Control reputation. See
[`docs/code-signing-policy.md`](../../../docs/code-signing-policy.md) for the
Windows signing policy and current signing status.
