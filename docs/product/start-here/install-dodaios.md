---
title: "Install Dodaios"
slug: install-dodaios
summary: "Install Dodaios on a desktop or headless Linux host, choose an update path, and protect your data during repair."
section: "Start here"
section_order: 1
order: 2
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [installation, setup, updates, windows, macos, linux, headless, pipx]
related: [first-run-setup, local-ai-providers, platform-support, troubleshooting]
---

The recommended one-line installer creates a **managed installation** in its
own Python environment, adds a desktop launcher where supported, and opens the
app. Managed desktop installs can receive published releases inside Dodaios.

No artificial intelligence provider is required for installation. Connect an
online provider or a compatible local model after the app opens.

## Before You Start

You need:

- a supported 64-bit Windows, macOS, or glibc-based Linux computer;
- Python 3.11 through 3.14 and Git;
- an internet connection and writable space for the app and models; and
- permission to approve a package-manager prompt when a tool is missing.

A missing Python is downloaded as a private copy, and so is a missing Git on
Windows; macOS and Linux offer Git through the system package manager. The macOS
desktop launcher also needs the Xcode Command Line Tools. When automatic setup is
unavailable, the installer shows the manual next step.

Node.js 18 or newer enables some Dodaios-Agent worker tools and integrations but
is optional. A graphics processor is also optional.

> [!warning] Enter provider credentials only in **API Keys & Providers** inside
> the app. Never put a credential in an install command, chat, voice request,
> screenshot, or configuration file.

## Choose an Installation

| Choice | What you get | How updates work | Best for |
|---|---|---|---|
| One-line desktop installer | Full app, local voice support, launcher, and managed environment | In-app published releases | Most users |
| Native desktop installers (`.exe`, `.dmg`, `.deb`, `.AppImage`) | Packaged desktop app and `dodaios` CLI with no Python setup | In-app published releases (`.exe`, `.dmg`, `.AppImage`) or `apt` (`.deb`) | A desktop install without a terminal |
| One-line `--headless` installer | Smaller browser-based server | `dodaios update` while the server is stopped | Linux without a display |
| PyPI with `pipx` | Isolated base package and `dodaios serve` | `pipx upgrade dodaios` | Existing `pipx` users |
| Manual clone or environment | Source and profile you choose | Your Git and Python workflow | Contributors and custom hosts |

The one-line desktop installer and downloaded `.exe`, `.dmg`, and `.AppImage`
installers update inside the app. Linux `.deb`, PyPI (`pipx`), and manual
copies update outside it, and their update button says so.

## Install with the Recommended Installer

### Windows

1. Open **PowerShell** from the Start menu as a regular user.
2. Run the official installer:

   ```powershell
   irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
   ```

3. Nothing to approve: if Python or Git is missing, the installer downloads
   a private copy for Dodaios into `%LOCALAPPDATA%\Dodaios\tools`, without
   administrator rights. It offers WinGet only if that download fails.
4. Keep PowerShell open until the installer reports that the app is ready.
   The app opens and becomes available through Windows Search.

The PowerShell installer sets up a managed Python environment. The separate
`Dodaios-Setup-x64.exe` download contains a packaged desktop app. Windows
Application Control applies to the programs launched by either installation.

If Windows names **Smart App Control** or **VerifiedAndReputableDesktop** in
a block, note the exact file it blocked. In that file’s **Properties**,
look for **Digital Signatures** and inspect the signer and signature status.
A matching SHA-256 checksum confirms you have the published bytes. Windows
checks publisher trust and reputation separately. See the
[Code signing policy](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md)
for the current Windows signing status and signer details; each release's
workflow log states whether its setup was signed. If Windows blocks the setup
or an installed executable, keep the protection enabled and report the release,
filename, and block message to the maintainers.

### macOS or Linux

1. Open **Terminal**.
2. Choose the desktop command, or the headless command on a Linux server:

   ```bash
   # Desktop on macOS or Linux
   curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash

   # Headless Linux
   curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash -s -- --headless
   ```

3. Confirm the installation. A missing Python is downloaded as a private
   copy without a prompt; a missing Git or Linux desktop package is offered
   through your package manager.
4. Wait for all six phases. Desktop installs open from Spotlight or the Linux
   application menu. Headless installs print a local browser address.

> [!note] These commands download the current public installer. Review the
> [Windows source](https://github.com/Dodaios/Dodaios/blob/main/install/install.ps1)
> or [macOS and Linux source](https://github.com/Dodaios/Dodaios/blob/main/install/install.sh)
> first if you want to inspect it.

## Download a Native Desktop Installer

Prebuilt installers are published on
[GitHub Releases](https://github.com/Dodaios/Dodaios/releases) for every
release tag.

### Windows (`.exe`)

Download `Dodaios-Setup-x64.exe` and run the per-user wizard (no administrator
rights required). The setup installs **Dodaios** into
`%LOCALAPPDATA%\Programs\Dodaios`, optionally adds `dodaios` to `PATH`, and
supports in-app updates. Check the
[Code signing policy](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md)
for Windows Authenticode signing details.

### macOS (`.dmg`)

Download `Dodaios-macOS-arm64.dmg` (Apple Silicon) or `Dodaios-macOS-x64.dmg`
(Intel), open the disk image, and drag `Dodaios.app` into **Applications**.

- **Signed and notarized releases:** Open **Dodaios** with a normal
  double-click.
- **Unsigned or ad-hoc releases on macOS 15 Sequoia and newer:** Double-click
  **Dodaios** once and dismiss the warning, then open **System Settings >
  Privacy & Security**, scroll to **Security**, and choose **Open Anyway**.
  The failed launch is required so **Open Anyway** appears (Apple removed the
  Finder right-click shortcut for unsigned apps in Sequoia).
- **Unsigned or ad-hoc releases on macOS 14 Sonoma and earlier:** Right-click
  (or Control-click) `Dodaios.app` in Finder, choose **Open**, then choose
  **Open** again.
- From **Terminal** on any macOS version, you can clear quarantine directly:

  ```bash
  xattr -dr com.apple.quarantine "/Applications/Dodaios.app"
  ```

### Linux (`.deb` and `.AppImage`)

On Debian and Ubuntu systems, download `dodaios_<version>_amd64.deb` from
[GitHub Releases](https://github.com/Dodaios/Dodaios/releases) and install it
with `apt`:

```bash
sudo apt install ./dodaios_<version>_amd64.deb
```

The Debian package registers **Dodaios** in the application menu and puts
`dodaios` on `PATH`. Update a `.deb` install by installing a newer `.deb`
package with `apt`.

For other 64-bit glibc Linux distributions, download
`Dodaios-Linux-x86_64.AppImage`, mark it executable, and run it:

```bash
chmod +x Dodaios-Linux-x86_64.AppImage
./Dodaios-Linux-x86_64.AppImage
```

On hosts without FUSE, run the AppImage with `--appimage-extract-and-run` (or
set `APPIMAGE_EXTRACT_AND_RUN=1`).

## Verify a Download

Before running a downloaded desktop installer, verify both its checksum and
its GitHub Actions build provenance.

1. Download `installers-SHA256SUMS.txt` from the same release alongside the
   installer and compare the SHA-256 digest:

   ```bash
   # Linux
   sha256sum --ignore-missing -c installers-SHA256SUMS.txt

   # macOS
   shasum -a 256 --ignore-missing -c installers-SHA256SUMS.txt
   ```

   ```powershell
   # Windows PowerShell
   Get-FileHash .\Dodaios-Setup-x64.exe -Algorithm SHA256
   Select-String -Path .\installers-SHA256SUMS.txt -Pattern 'Dodaios-Setup-x64\.exe'
   ```

2. Verify the Sigstore build provenance attestation with the GitHub CLI
   (replace `<file>` and `<version>` with the downloaded file and release
   version):

   ```bash
   gh attestation verify <file> -R Dodaios/Dodaios \
     --signer-workflow Dodaios/Dodaios/.github/workflows/desktop-installers.yml \
     --source-ref refs/tags/v<version>
   ```

Checksums confirm the bytes match the release manifest, and
`gh attestation verify` confirms the file was built by the official
`Desktop installers` workflow for that release tag. See the
[Code signing policy](https://github.com/Dodaios/Dodaios/blob/main/docs/code-signing-policy.md)
for Windows Authenticode signing status.

## Install the Isolated PyPI Package

If you already have `pipx`, install the smaller browser-based server without a
managed source checkout:

```bash
pipx install dodaios
dodaios serve
```

Open the printed local address. This option has no native desktop launcher or
in-app updater. Upgrade it with `pipx upgrade dodaios` (the earlier `personal-jarvis` package name stays available as a thin alias).

On **Intel macOS 13 or later** and **Windows ARM64**, supply the project's
native package index when installing or upgrading:

```bash
pipx install dodaios --pip-args="--find-links https://dodaios.github.io/Dodaios/native-crypto/50.0.2-1/simple/cryptography/"
pipx upgrade dodaios --pip-args="--find-links https://dodaios.github.io/Dodaios/native-crypto/50.0.2-1/simple/cryptography/"
```

This provides current cryptography without installing a compiler. The
recommended installer selects it automatically. Apple Silicon uses the
standard PyPI command above.

## Complete the First Launch

1. The setup window lists the coding CLIs, keys, and local models it found. If
   none is ready, connect one AI: a subscription, an API key, or a free local
   model. The language buttons are at its top right.
2. Select **Start coding**. Voice and the wake word are optional, under
   **Configure voice & wake word**. Text works without microphone or desktop
   permissions.
3. To connect more later, open **Settings > API Keys**. The page title is **API
   Keys & Providers**. Connect only the services or local models you need.
4. On macOS, grant permissions to the installed app, not Terminal or Python,
   so they remain attached to the registered app.

Read [First-run setup](first-run-setup) for every choice or [Local AI
providers](local-ai-providers) to run a compatible model on your computer.

## Update or Repair an Installation

The download icon beside your name at the bottom of the sidebar shows **Update
available** for a newer **published GitHub Release**. **Update & restart** stages
that exact release and restarts Dodaios to refresh dependencies and desktop
files. It never offers unpublished `main` changes. A failed post-restart installation rolls back and reports the result.

Finish important work first. Restarting interrupts live terminal panes, which
reattach or resume where supported. Dodaios asks before interrupting missions.

Rerun the original one-line command to repair the managed checkout, Python
environment, models, or launcher. It keeps completed onboarding and installs
the newest published release.

A managed copy can also be updated from a terminal: quit the app, then run
`dodaios update`. `dodaios update --check` only reports whether a newer version
exists.

For a damaged checkout, repair moves the old folder to a dated backup and tries
to restore `data/`, the configuration file (`dodaios.toml`, or `jarvis.toml` on
older installs), `.env`, and `wiki/`. It reports failed copies and leaves the
backup in place. Operating-system credential storage is outside
the checkout and is not replaced.

Repair resets tracked application files, so it does **not** preserve arbitrary
source edits. Keep custom code in a manual clone and back up important data and
Wiki content separately.

For other installation types:

- Linux `.deb` installs update through `sudo apt install ./dodaios_<version>_amd64.deb`;
- `pipx` follows PyPI through `pipx upgrade dodaios`;
- manual clones follow your Git and Python workflow; and
- headless Linux cannot complete the desktop restart flow: stop the server, run
  `dodaios update`, and start the server again.

## How It Fits Together

1. **The installer checks the host.** It uses the Python and Git already
   installed and fetches a private copy of whichever is missing (on macOS and
   Linux, Git comes from the package manager after asking). It also detects a
   Linux display.
2. **The profile prepares the right surface.** Full adds desktop and supported
   local components; headless keeps the smaller server. Incompatible native
   parts are skipped while the rest remains available.
3. **Setup connects features.** Language and activation feed voice; providers
   supply chat, speech, and connected capabilities. Dodaios uses another
   compatible configured path or states what is missing.
4. **The install type controls maintenance.** Managed and downloaded desktop
   copies receive published releases in-app. PyPI and manual copies use their
   own workflow.

## Check That It Works

For desktop, confirm the installer's ready message, then close and reopen the
app from Windows Search, Spotlight, or the Linux application menu as **Dodaios**.

For headless or `pipx`, open the printed local address and confirm the setup
guide loads. Do not expose that administration address directly to the internet.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| **Python 3.11+ not found** or **git not found** | A tool is missing, old, or not visible | Approve the installer offer or install it officially, then recheck. Use Python 3.11-3.14. |
| Installation stops during **Dependencies** or **Voice models** | A download, disk, package, or model step failed | Read the error, check connection and free space, then rerun the installer. |
| The summary appears but no window opens | Launch was blocked, or Linux is headless | Try the registered launcher; on headless Linux, open the printed address. |
| **Update available** never appears | The install is manual, offline, or already current | Use the package or Git workflow for an unmanaged copy. |
| Repair cannot copy data | A file is locked or unwritable | Keep the dated backup and follow [Troubleshooting](troubleshooting) before copying manually. |
| Windows antivirus quarantines a file | The antivirus recorded a detection | Leave the file in quarantine. Record the detection name, affected filename and release version for the antivirus vendor and Dodaios maintainers. |
| PowerShell reports **Desktop app registration failed** and mentions a stable launcher identity | The managed installer stopped while registering the app with Windows | Read the warnings below the message. The installer prints the full log path when it can save it (`data/logs/install-desktop-integration.log` in the install folder, normally `~/.dodaios`). Include the relevant warning when reporting the failure. |
| Windows: a download or **Dependencies** step fails once | A dropped connection, or a file the antivirus still holds open | The installer retries on its own. If it still fails, run it again; finished parts are kept. |
| The window stays on **Updating…** | The installed interface build is missing | The page says so after a short wait, and the log names the missing folder. Run the installer again to restore it. |

## Next Steps

- Follow [First-run setup](first-run-setup) for language, permissions,
  activation, and providers.
- Read [Local AI providers](local-ai-providers) to run a compatible local model.
- Check [Platform support](platform-support) for desktop and headless differences.
- Use [Troubleshooting](troubleshooting) for deeper help.
