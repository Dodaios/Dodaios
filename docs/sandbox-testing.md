# Isolated Dodaios Sandbox — testing the public build safely

A throwaway, fully isolated copy of Dodaios, provisioned from a fresh clone of the
public GitHub repo, so you experience **exactly what a stranger downloading it
gets** — without touching your real config, data, or saved API keys.

## Why you can't just run a second copy

A second native Dodaios started from a clone would otherwise share three
machine-scoped things with your real install and quietly collide with it:

- the **Windows Credential Manager** namespace (`dodaios`, and `personal-jarvis`
  from before the rename) — it would read
  your real API keys (spending your billing) and could overwrite them;
- the **editable-install pin** — `pip install -e .` re-points the global
  `import dodaios` to the clone;
- your real **config and data** on disk.

The sandbox seals all of these.

## The four seams it seals

| Seam | How it's isolated |
|---|---|
| Python import | a dedicated venv inside the sandbox; the global `import dodaios` is untouched |
| Credentials | `keyring` is redirected to an isolated throwaway file backend — your real Credential Manager is never read or written |
| Config | `DODAIOS_CONFIG` points at the sandbox's own `jarvis.toml` |
| Data | the separate clone makes the repo-relative `data/` resolve inside the sandbox; `LOCALAPPDATA` is also redirected so the subsystems that use the OS user-data dir (board stats, user skills, contacts, cli config — `%LOCALAPPDATA%\Dodaios`) stay in the sandbox too, instead of the real shared location |

**Computer-Use is forced OFF** in the sandbox — a single physical machine cannot
sandbox global mouse/keyboard/screenshot actions. The sandbox talks and shows its
UI; it never drives your desktop. **Voice stays ON.**

## Use it

```powershell
# 1. Provision from GitHub (fresh clone, isolated venv, isolation proofs):
pwsh scripts\sandbox\new-dodaios-sandbox.ps1

# 2. CLOSE your real Dodaios first — voice shares the one mic/speakers.

# 3. (optional) put one provider key in the sandbox's .env, then launch:
pwsh ..\Jarvis-Sandbox\run-sandbox.ps1

# 4. When done, tear it down (goes to the Recycle Bin, reversible):
pwsh scripts\sandbox\remove-dodaios-sandbox.ps1
```

The sandbox runs on its own port (default 47830), so it never clashes with your
real app on 47821. A release tag carries the prebuilt web UI, so
`-Ref v<version>` needs no Node build. `main`, the default, does not: the
provisioner then warns `no prebuilt UI found`, and you build it once with
`npm ci && npm run build` in the sandbox's `dodaios/ui/web/frontend`.

## Useful flags

| Flag | Effect |
|---|---|
| `-SandboxRoot <path>` | where to build it (default: a `Jarvis-Sandbox` sibling of the repo) |
| `-Ref <branch\|tag>` | which branch or release tag to clone (default: `main`) |
| `-Port <int>` | sandbox web/admin port (default: 47830) |
| `-Force` | replace an existing sandbox (old one goes to the Recycle Bin) |
| `-Launch` | provision **and** launch in one go (otherwise it prints the launch command) |

## What "isolated" is proven by

The provisioner prints PASS/FAIL for each before it ever launches: the sandbox's
`import dodaios` resolves inside the sandbox; the global `import dodaios` is
unchanged from the baseline; the keyring backend is the file store (not
`WinVaultKeyring`); and the prebuilt UI is present (only in a release tag).
