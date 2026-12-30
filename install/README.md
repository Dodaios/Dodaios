# `install/` — Quick-install bootstrap

This directory ships the one-liner installer for Dodaios. Users
never read these files; they just paste the URL into their shell.

## End-user one-liner

```powershell
# Windows (PowerShell)
irm https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.ps1 | iex
```

```bash
# macOS / Linux
curl -fsSL https://raw.githubusercontent.com/Dodaios/Dodaios/main/install/install.sh | bash
```

When Python 3.11+ and Git are already present, the installer is
**non-interactive**, apart from one Yes/No question before it starts on macOS
and Linux (none without a terminal or with `DODAIOS_INSTALL_YES=1`) and, on a
Linux desktop, one about missing window-control tools (`xdotool`, `wmctrl`). A
missing Python is fetched as a private per-user copy through uv, without
administrator rights and without asking; on Windows a missing Git is fetched the
same way. Only when that download fails, or when Git is missing on macOS or
Linux, Stage 1 lists the missing items and asks once before using the host's
native package manager. It waits, refreshes the current process environment,
re-checks both commands, and continues the same install run; no second one-liner
is needed. All other setup questions remain in the app's one-time first-launch
onboarding.

The installer installs the **full profile** (design 2026-07-07): everything in
the repository — desktop app, telephony, chat channels, local voice models —
skipping only what the OS cannot run. It explains each step and launches the
app as its last action. Re-running the one-liner updates in place and never
re-runs setup. `--headless` keeps the minimal torch-free base (the tiny-VPS /
advanced path).

GUI installs also register Dodaios with the current desktop shell:
Windows Search and Installed Apps, Spotlight via a per-user macOS app bundle,
or the Linux application menu. The in-app updater and first desktop launch
repair these artifacts, and uninstall removes them again. Developer checkouts
and headless Linux hosts are deliberately not registered.

On macOS, every launch path enters through the same app bundle so privacy
grants stay attached to one identity. The source installer compiles a small
native launcher (`dodaios/setup/macos_stub_launcher.c`) into
`Dodaios.app` (a bundle from before the rename, `Personal Jarvis.app`, is
renamed once), signs it with a per-user code-signing certificate it
creates on the first run (macOS asks for the login password once to trust
it; grants then survive every rebuild and update), verifies the identity from
inside a LaunchServices process, and preserves the bundle unchanged across
ordinary updates. Without that certificate the launcher is ad-hoc signed and a
rebuild costs one round of re-granting. A separately distributed binary still requires the release
pipeline's Developer-ID signing and notarization. The installer stops instead of
claiming success if the full profile or app-bundle registration fails.

Apple does not permit an installer to silently grant Microphone, Screen
Recording, Accessibility, Input Monitoring or input-control access, so the
installer asks for none of them and neither does the first launch. Dodaios asks at the moment a feature you start needs a permission: the first
dictation asks for the microphone, the first screen capture asks for Screen
Recording, and so on, each through Apple's own dialog or System Settings pane.
If you decline, only that one feature is unavailable, with one click to the
right System Settings pane (one short toast offers it), and everything else (typed
chat included) keeps working. `dodaios permissions reset <permission>` makes macOS ask
again. This is how the app is built to behave; it has not been exercised on a real
Mac yet (unverified).

## Current cryptography on every architecture

The installer uses cryptography 50.0.2 or newer and AsyncSSH 2.24.0 or newer
on every supported architecture. Intel macOS 13+ and Windows ARM64 receive
hash-pinned native wheels from the project's supplemental package index;
Apple Silicon, Windows x64 and Linux use upstream PyPI wheels. Users do not
need Rust or OpenSSL development tools. The full profile and frozen browser
helper use the same reviewed builds.

For a manual source checkout, use `python scripts/pip_install.py -e '.[full]'`
to select the supplemental index automatically. A raw `pip` or `pipx` install
on Intel macOS or Windows ARM64 needs
`--find-links https://dodaios.github.io/Dodaios/native-crypto/50.0.2-1/simple/cryptography/`
(pass it through `pipx --pip-args` when using pipx).

Maintainers build both native wheels with the **Native cryptography wheels**
workflow, which validates source hashes, native architecture, linked system
libraries and security/compatibility contracts. Record the successful artifacts'
SHA256 values in `packaging/native-crypto.json`. Generate the static index with
`python scripts/native_crypto_index.py --artifacts <downloaded-wheels> --output <pages-checkout>`
and push it to the `native-crypto-index` branch, whose Pages workflow verifies
the artifact hashes again before deployment. Wait for deployment before regenerating
the application locks. Preserve older version directories; never replace a
published wheel. A rebuilt wheel needs a new `build_revision`, even when the
upstream version is unchanged. Keep the explicit uv index URL and pipx example
in sync, then run the portable matrix and native runtime CI jobs before merging.

Compile from project metadata so uv applies the **explicit** cryptography source.
The output uses a flat `--find-links` page for pip; a generic extra index would
query Pages for every unrelated dependency. The browser sidecar project mirrors
its `requirements.in`, enforced by `check_requirements_sync.py`.

```bash
uv pip compile --universal --generate-hashes --emit-find-links \
  --python-version 3.11 --output-file=requirements.txt pyproject.toml \
  --find-links https://dodaios.github.io/Dodaios/native-crypto/50.0.2-1/simple/cryptography/ \
  --config-file packaging/native-crypto-uv.toml \
  --default-index https://pypi.org/simple --keyring-provider disabled --no-progress --color never
uv pip compile --universal --generate-hashes --emit-find-links \
  --python-version 3.11 --output-file=requirements-full.txt --extra=full \
  --constraint=requirements.txt --constraint=packaging/full-constraints.txt pyproject.toml \
  --find-links https://dodaios.github.io/Dodaios/native-crypto/50.0.2-1/simple/cryptography/ \
  --config-file packaging/native-crypto-uv.toml \
  --default-index https://pypi.org/simple --keyring-provider disabled --no-progress --color never
uv pip compile dodaios/assets/browser/pyproject.toml --universal --generate-hashes --emit-find-links \
  --python-version 3.12 --no-header --output-file=dodaios/assets/browser/requirements.lock \
  --config-file packaging/native-crypto-uv.toml \
  --find-links https://dodaios.github.io/Dodaios/native-crypto/50.0.2-1/simple/cryptography/ \
  --default-index https://pypi.org/simple --keyring-provider disabled
uv lock --config-file packaging/native-crypto-uv.toml --default-index https://pypi.org/simple
```

## File layout

| File              | Stage | Responsibility |
|-------------------|-------|----------------|
| `install.ps1`     | 1     | Windows bootstrap: Python+Git detect/install/re-check, clone, venv with pip and `packaging`, exec `installer.py`. |
| `install.sh`      | 1     | macOS/Linux bootstrap: same flow through native package managers, POSIX bash. |
| `installer.py`    | 2     | Python orchestrator: full-profile install, model prefetch, worker CLI, desktop registration, launch (last). |
| `../dodaios/setup/install_ui.py` | 2 | How Stage 2 draws in the terminal (standard library only). |
| `install-verify.sh`, `install-verify.ps1` | before 1 | Verifying one-liner: checks the release signatures, then runs Stage 1 (`TRUST_ROOT.md`). |
| `uninstall.sh`, `uninstall.ps1` | -     | Uninstaller, see below. |
| `update-contract.json` | - | Tells the in-app updater where this release keeps its files (`docs/desktop-installers.md`, section 6). |
| `README.md`       | docs  | This file. |

## Why two stages?

Stage 1 is shell-native because it must work before Python or Git exists. Its
prerequisite state machine stays explicitly marked and is exercised directly
by unit tests, while Stage 2 remains in testable Python.

Everything that needs branching logic (platform detection, optional
extras, error recovery, progress) lives in `installer.py`, where
we get unit tests, exceptions with tracebacks, and a real argument
parser. The trade-off: an extra `python install/installer.py` step at the
end of stage 1.

## End-user flags

All flags are forwarded from stage 1 to `installer.py`:

```powershell
irm https://.../install.ps1 | iex                  # full profile + launch (setup runs in-app)
irm https://.../install.ps1 | iex -- --no-launch   # install only, no app start
irm https://.../install.ps1 | iex -- --headless    # minimal server mode (torch-free base; starts the headless server)
irm https://.../install.ps1 | iex -- --dry-run     # print plan, do nothing
```

(`--no-wizard` and `--with-voice-local` are still accepted as deprecated
no-ops — the installer never runs a terminal wizard anymore, and the full
profile already includes the local voice extras.)

The shell syntax for forwarding (`--` vs. no separator) depends on the
shell and PowerShell version. The safest pattern for ad-hoc testing is to
clone manually and call `installer.py` directly:

```bash
git clone https://github.com/Dodaios/Dodaios ~/.dodaios
cd ~/.dodaios && python -m venv .venv
. .venv/bin/activate           # Windows: .\.venv\Scripts\Activate.ps1
pip install packaging
python install/installer.py --dry-run
```

## Uninstalling

The normal path is the uninstaller the installer put on disk. It removes the
install folder, the autostart entry, and the keychain entries. `--dry-run`
previews, `--yes` skips the confirmation:

```powershell
# Windows (PowerShell)
& "$env:USERPROFILE\.dodaios\install\uninstall.ps1"
```

```bash
# macOS / Linux
bash ~/.dodaios/install/uninstall.sh
```

If that script is missing or refuses to start, the app uninstalls itself. This
is the same job without the bootstrap wrapper, and it is the path to use on
installs from 1.1.0 and 1.1.1, which shipped an uninstaller that could not run
on macOS at all:

```bash
# macOS / Linux
~/.dodaios/.venv/bin/python -m dodaios --uninstall
```

```powershell
# Windows (PowerShell)
& "$env:USERPROFILE\.dodaios\.venv\Scripts\python.exe" -m dodaios --uninstall
```

## How it looks in a terminal

Both stages share one look: the hooded figure beside the pixel wordmark (the
README banner, drawn with half blocks), a gold pill per phase, a check per
finished step with its time on the right, a red rail under a failure with
what to try, and a framed card at the end with the total time. The shell
stage draws the hero and phases 1-3 (`installer-ui` block in `install.sh`
and `install.ps1`), `dodaios/setup/install_ui.py` draws phases 4-6; the
figure and wordmark bitmaps in the two scripts must stay identical
(`tests/unit/install/test_install_ui_shell.py`).

All three decide what the terminal can show by the same rules:

| Situation | What the installer does |
|---|---|
| Output is not a terminal (a pipe, a file, CI) | No colour, no spinner; a waiting step prints its label once. `FORCE_COLOR=1` brings colour back for logs that render it. |
| `NO_COLOR` is set, or `TERM=dumb` | No colour at all; phases read `[2/6] Download`. |
| No UTF-8 locale, `TERM=linux` or `vt*`, or `DODAIOS_INSTALL_ASCII=1` | Plain ASCII glyphs and typography, no art. |
| A classic Windows console | Only glyphs its default font (Consolas) draws; Windows Terminal gets the full set. |
| Narrower than 80 columns | The wordmark without the figure; under 58 columns a one-line title. The final card drops its frame when it does not fit. |
| 256 colours only | The same look on the nearest xterm colours. |

Spinners only redraw while a real command runs; no step waits for effect.

## Environment overrides

| Variable                  | Effect |
|---------------------------|--------|
| `DODAIOS_INSTALL_REPO`    | Clone from a fork instead of the upstream repo. |
| `DODAIOS_INSTALL_REF`     | Install this branch/tag instead of the newest published release (falls back to `main` when no release can be looked up). |
| `DODAIOS_INSTALL_DIR`     | Install to a directory other than `~/.dodaios` (an earlier `~/.personal-jarvis` stays recognized). |
| `DODAIOS_INSTALL_PREREQS` | `ask` (default), `auto` (explicit unattended consent), or `never`. |
| `DODAIOS_INSTALL_YES`     | Skip the opening Yes/No question (macOS and Linux). |
| `DODAIOS_PYTHON`          | Use one explicit Python interpreter; the pin is authoritative. |
| `JARVIS_INSTALL_NO_PIP`   | Skip the pip steps (re-run only prefetch / launch; `JARVIS_`-only). |
| `DODAIOS_INSTALL_ASCII`   | Draw with plain ASCII: no Unicode glyphs and no art, for a terminal whose font lacks them. |

Each `DODAIOS_` variable in this table also accepts its earlier `JARVIS_` spelling
(`JARVIS_INSTALL_DIR`, `JARVIS_INSTALL_REF`, `JARVIS_PYTHON`, ...). When both
spellings are set to different values, the `DODAIOS_` one is used and the
installer names the option.

## Local development of the installer

```bash
# Syntax-check both shells
bash -n install/install.sh
pwsh -NoProfile -Command "Get-Content install/install.ps1 | Out-Null"

# Lint the Python orchestrator
ruff check install/installer.py
python -m py_compile install/installer.py

# Dry-run end-to-end (no pip, no launch)
python install/installer.py --dry-run --no-launch
```

## CI smoke test

`.github/workflows/installer-smoke.yml` installs the headless profile on a fresh
Linux runner (macOS on request), boots the server and checks that it answers. A
second job runs the signed `install-verify.sh` of the latest release.

## Future work

- A short install URL that redirects to raw.githubusercontent.com.
