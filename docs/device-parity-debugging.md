# Device Parity Debugging — "works on the dev box, broken on device X"

**The single most expensive misdiagnosis in this project:** a feature behaves
differently on a second device (test Windows box, test Mac, a fresh install)
and the difference is treated as a code bug. Historically, most of these
reports were NOT code bugs — they were one of three divergence layers below.
This document is the binding triage ritual: check the layers **in order**, and
never diagnose a cross-device defect without stating which layer it is.

---

## Why a second device is never "the same Dodaios"

The dev box runs the live working tree: every fix takes effect immediately,
including uncommitted ones, on top of a configuration that has grown for
months (multiple provider families with keys, a trained wake word, realtime
mode, wiki content, activated skills). A second device runs **the published
code** with **an empty or minimal setup**. Identical code therefore does NOT
mean identical behavior — by design, features gate on capabilities and
degrade quietly when a key or provider is missing.

## Layer 1 — Version lag (check FIRST, takes 2 minutes)

The device may simply run older code.

- **On the device:** read the running version in the app (the update button in
  the sidebar says "You have v…") or `GET /api/update/status` → `current`. Do not trust "I just
  reinstalled" — reinstalls have picked up stale checkouts and pre-release
  builds before.
- **On the dev box:** `git describe --tags`, then
  `git log --oneline public/main..main` (unpublished commits) and
  `git status --short` (uncommitted work — exists on the dev box ONLY).
- **Delivery pipeline facts:** a fresh install clones the newest published
  release tag (`install/install.sh` / `install.ps1`; `DODAIOS_INSTALL_REF`
  picks another ref, `main` is the fallback when no release can be looked
  up); the in-app updater (`dodaios/ui/web/update_routes.py`) moves a
  managed install only between **published GitHub Releases** — pushing a tag
  without publishing a Release updates nobody.

A fix that lives only as an uncommitted edit or an unpublished commit does
not exist anywhere else in the world. Ship it before expecting it on a device.

## Layer 2 — Setup divergence (the usual culprit after a fresh install)

Configuration, credentials, and data **never travel with the code** — that is
deliberate credential protection, not a sync failure: `data/`, `.env`,
`jarvis.toml` (`dodaios.toml` on a new install), the OS keyring, and the Vault
are untracked.

A fresh install therefore starts with: no keys, default providers, default
mode, no wake word, no wiki, no skills, no trained voices. Because every tier
resolves through key-aware fallback chains (AP-22), a missing key does not
error — it silently lands on a simpler path or a degradation message. To the
user this reads as "the feature is broken on this device".

**Compare the two machines' setups before debugging anything:**

- **Two commands:** `python -m dodaios --doctor --json` (what is registered and
  ready versus advertised but missing) and `python -m dodaios --check --json`
  (the hardware) on both devices. Each prints one JSON line per component with
  `status`, `message` and `hint`; diff the outputs.
- Manual cross-check: API Keys on both devices, including the realtime voice
  provider under API Keys > Live calls; wake word set; skills activated.

If the setups differ, align them (in the app: every failure a person can hit
must be fixable there) and re-test **before** filing a bug.

## Layer 3 — OS gaps (only after layers 1+2 match)

Only when the device runs the same version with an equivalent setup and a
feature still misbehaves is an OS-specific defect plausible (macOS
permissions, window control, audio backends). Then the OS-parity rules apply:
`docs/os-parity.md` and "Works for every user" in `AGENTS.md`. File it as a
tracked parity gap, not folklore.

---

## Release completeness (the layer-1 prophylaxis)

A release is cut from `main` by `release-cut.yml`
([ci-pipeline.md](ci-pipeline.md#3-releases-installers-and-updates)), so a fix
that is not on `main` is not in it. This fail-closed script checks that by hand,
from the repo root (no workflow runs it; `--remote origin` when the checkout has
no `public` remote):

```bash
python scripts/ci/check_release_completeness.py                  # before the cut
python scripts/ci/check_release_completeness.py --verify-release # after publishing
```

What it enforces (and why each item exists):

1. **Dirty tree** — every dirty file is either committed by its owning
   session or **explicitly excluded via `--ack-dirty`** (the gate prints the
   list). Never silently cut a release that lacks visible local fixes.
2. **Reconcile** — the branch must not be behind `public/main`.
3. **Published Release** (`--verify-release`) — the GitHub **Release** must be
   published, not just the tag pushed; the in-app updater follows
   `releases/latest`, so a tag alone updates nobody.
4. **Dist freshness** — where the frontend `dist/` bundle is tracked, it must be
   at least as new as the frontend sources. `main` does not track it; the
   release cut builds it for the tag.
5. **Version parity** — `dodaios/__init__.py` and `pyproject.toml` agree.
