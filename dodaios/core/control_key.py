"""Per-user Jarvis Control key — generation, cross-platform storage, rotation.

One credential, two doors: the key unlocks the browser UI (the AuthGate's
"Control Key" prompt mints an HttpOnly session from it) AND authenticates the
local Control API. It is auto-generated on first boot; the user may replace it
with a memorable value of their own via :func:`set_control_key`.

Open-source contract: every install owns a unique key (no shared secret baked
into the package). The key authenticates the local Control API (``/api/control/*``)
so other LOCAL agents (Codex CLI, Claude Code, a test harness) can drive Jarvis —
read settings, switch providers, change language — without Computer-Use.

Storage is the OS keyring when available (Windows Credential Manager / macOS
Keychain / Linux Secret Service) under the existing ``KEYRING_SERVICE``. On a
headless Linux VPS without a Secret Service daemon ``cfg.set_secret`` silently
returns ``False`` — so a ``0600`` file fallback (under the data dir) is
mandatory; the key must never be lost on restart. Read order: keyring ->
``JARVIS_CONTROL_API_KEY`` env seed -> file. A seed that was replaced in the app
comes last, so it stays replaced after a restart; a new value counts again.

Security: the key is NEVER exported into ``os.environ`` during normal operation
(a spawned worker would inherit it and leak it via ``/proc/<pid>/environ`` on
Linux), and an operator's seed is taken out of it at boot (:func:`boot_control_key`).
It is read once per process and the cache is cleared in forked children.
Logs/UI lists show only the masked form (``jctl_…last4``); the clear value
crosses the wire solely on the dedicated key-reveal endpoint.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import stat
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

from dodaios.core import config as cfg
from dodaios.core.branding import (
    CONTROL_KEY_PREFIX as KEY_PREFIX,
)
from dodaios.core.branding import (
    MACOS_APP_DIR_NAMES as _MACOS_APP_DIR_NAMES,
)
from dodaios.core.branding import (
    MACOS_BUNDLE_ID as _MACOS_BUNDLE_ID,
)
from dodaios.core.env_prefix import accepted_names
from dodaios.core.redact import hold_secret

logger = logging.getLogger(__name__)

KEYRING_SLOT = "jarvis_control_api_key"
ENV_VAR = "JARVIS_CONTROL_API_KEY"
_FILE_NAME = ".control_api_key"
_SEED_FILE_NAME = ".control_api_key.env-seed"
_REPLACED_SEED_FILE_NAME = ".control_api_key.replaced-seed"
_MACOS_OWNER_FILE_NAME = ".control_api_key.macos-owner"
_TOKEN_BYTES = 32  # 256-bit

# Authentication runs on every protected HTTP request. Reading a macOS
# Keychain item's secret data on every comparison used to produce one password
# dialog per request when the item's ACL belonged to an older Python launcher.
# Serialize the first read and retain the successful result for this process.
# ``cfg.secret_revision`` invalidates the cache after any in-process write.
_control_key_lock = threading.RLock()
_cached_control_key: str | None = None
_cached_secret_revision = -1
#: The operator's seed once :func:`boot_control_key` took it out of ``os.environ``.
_env_seed: str | None = None
#: Whether the seed file belongs to another app on this folder, which ran at our start.
_seed_is_borrowed = False

# User-chosen key rules. The key doubles as an RFC-6750 Bearer token (CLI /
# local agents) and as the value typed into the browser unlock form, so it
# must stay header-safe: no spaces, URL-safe characters only. The minimum
# length keeps a memorable passphrase from degrading into a guessable PIN.
MIN_CUSTOM_KEY_LENGTH = 12
MAX_CUSTOM_KEY_LENGTH = 128
_CUSTOM_KEY_RE = re.compile(r"^[A-Za-z0-9._~-]+$")


class ControlKeyValidationError(ValueError):
    """A user-chosen control key failed the format/strength rules."""


# The literal value shipped as the default in docker-compose.yml. It is
# world-known (public repo, public image) the moment it is ever used
# unmodified, so it must never be accepted as a real key — wherever it is
# found (keyring, file fallback, or the env seed) it is treated exactly as if
# no key were configured at all.
SHIPPED_PLACEHOLDER_KEY = "jctl_local_sandbox_change_me_before_any_real_use"

#: Every example value this repository has ever printed for the key. The
#: Dockerfile's usage comment used to show ``jctl_change_me``; a copied
#: example is as public as the compose default.
PUBLIC_EXAMPLE_KEYS = frozenset({SHIPPED_PLACEHOLDER_KEY, "jctl_change_me"})

_warned_shipped_placeholder = False


def _clear_control_key_cache() -> None:
    """Forget the in-process key without touching persistent storage."""
    global _cached_control_key, _cached_secret_revision, _env_seed, _seed_is_borrowed
    with _control_key_lock:
        _cached_control_key = None
        _cached_secret_revision = -1
        _env_seed = None
        _seed_is_borrowed = False


def _after_fork_in_child() -> None:
    """Do not make a forked worker an accidental holder of the parent key."""
    global _control_key_lock
    _control_key_lock = threading.RLock()
    _clear_control_key_cache()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork_in_child)


def _warn_shipped_placeholder_once() -> None:
    """Log a single, clear warning the first time the placeholder is seen.

    ``get_control_key()`` can be called on every request (via
    ``verify_control_key``); logging on every call would flood the log, so
    this fires once per process.
    """
    global _warned_shipped_placeholder
    if _warned_shipped_placeholder:
        return
    _warned_shipped_placeholder = True
    logger.warning(
        "Dodaios Control API key is set to the shipped placeholder value "
        "from docker-compose.yml — refusing it and treating it as if no key "
        "were configured. Set %s to a fresh random value before exposing the "
        "control surface.",
        ENV_VAR,
    )


def generate_control_key() -> str:
    """A fresh 256-bit URL-safe key with a greppable ``jctl_`` prefix."""
    return f"{KEY_PREFIX}{secrets.token_urlsafe(_TOKEN_BYTES)}"


def mask_control_key(key: str | None) -> str:
    """``jctl_…last4`` (or ``…last4`` for a user-chosen key) for logs / UI.

    Empty string for a missing key. The ``jctl_`` prefix is only echoed when
    the key actually carries it — a user-chosen key must not be dressed up as
    a generated one.
    """
    if not key:
        return ""
    tail = key[-4:] if len(key) >= 4 else key
    prefix = KEY_PREFIX if key.startswith(KEY_PREFIX) else ""
    return f"{prefix}…{tail}"


def control_key_file() -> Path:
    """Path of the ``0600`` fallback file.

    ``JARVIS_DATA_DIR`` wins; otherwise the data dir sits next to the resolved
    config (``resolve_config_path().parent / "data"``) so it co-locates with the
    rest of Jarvis's runtime state on both desktop and a VPS.
    """
    base = os.environ.get("JARVIS_DATA_DIR")
    if base and base.strip():
        data_dir = Path(base.strip())
    else:
        data_dir = cfg.resolve_config_path().parent / "data"
    return data_dir / _FILE_NAME


def _macos_owner_file() -> Path:
    """Non-secret stamp recording which app requirement owns the Keychain item."""
    return control_key_file().with_name(_MACOS_OWNER_FILE_NAME)


def _macos_app_identity_token() -> str | None:
    """Return the canonical app's designated-requirement fingerprint.

    Keychain item ACLs trust the creating process by its code-signing
    designated requirement. A Developer-ID build keeps that requirement across
    releases; the locally generated ad-hoc bundle has a CDHash requirement that
    changes only when the bundle is rebuilt. Mirroring that value lets us know
    when a legacy item needs one ownership migration without weakening its ACL.
    """
    if sys.platform != "darwin":
        return None
    try:
        from Foundation import NSBundle

        bundle = NSBundle.mainBundle()
        bundle_id = str(bundle.bundleIdentifier() or "")
        bundle_path = Path(str(bundle.bundlePath() or "")).resolve()
        executable = Path(str(bundle.executablePath() or "")).resolve()
        # Both install locations are canonical: the installer prefers
        # /Applications and falls back to ~/Applications (BUG-161, BUG-216).
        # So is the bundle's earlier name, until the rename has reached it.
        expected = {
            (root / name).resolve()
            for root in (Path("/Applications"), Path.home() / "Applications")
            for name in _MACOS_APP_DIR_NAMES
        }
        executable_root = bundle_path / "Contents" / "MacOS"
        if (
            bundle_id != _MACOS_BUNDLE_ID
            or bundle_path not in expected
            or not executable.is_file()
            or not executable.is_relative_to(executable_root)
        ):
            return None

        verified = subprocess.run(
            ["/usr/bin/codesign", "--verify", str(bundle_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=3,
        )
        if verified.returncode != 0:
            return None
        displayed = subprocess.run(
            ["/usr/bin/codesign", "--display", "--requirements", "-", str(executable)],
            capture_output=True,
            text=True,
            check=False,
            timeout=3,
        )
        if displayed.returncode != 0:
            return None
        requirement = next(
            (
                line.partition("designated =>")[2].strip()
                for line in (displayed.stderr + displayed.stdout).splitlines()
                if "designated =>" in line
            ),
            "",
        )
        if not requirement:
            return None
        digest = hashlib.sha256(requirement.encode("utf-8")).hexdigest()
        return f"designated-requirement-v1:{digest}"
    except Exception:  # noqa: BLE001 - identity discovery must fail closed
        return None


def _read_macos_owner() -> str | None:
    try:
        value = _macos_owner_file().read_text(encoding="utf-8").strip()
        return value or None
    except OSError:
        return None


def _write_macos_owner(value: str) -> bool:
    """Atomically persist the non-secret owner stamp with private permissions."""
    path = _macos_owner_file()
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(value, encoding="utf-8")
        if os.name == "posix":
            os.chmod(temporary, stat.S_IRUSR | stat.S_IWUSR)
        os.replace(temporary, path)
        return True
    except OSError:
        return False
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _remove_macos_owner() -> None:
    try:
        _macos_owner_file().unlink(missing_ok=True)
    except OSError:
        pass


def _macos_keychain_item_exists() -> bool:
    """Check item attributes without requesting its protected secret data.

    Looks under the current credential service and every legacy one: a key
    saved before the service was renamed is still the item to adopt.
    """
    if sys.platform != "darwin":
        return False
    for service in (cfg.KEYRING_SERVICE, *cfg.LEGACY_KEYRING_SERVICES):
        try:
            result = subprocess.run(
                [
                    "/usr/bin/security",
                    "find-generic-password",
                    "-s",
                    service,
                    "-a",
                    KEYRING_SLOT,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=3,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if result.returncode == 0:
            return True
    return False


def _platform_credential_store_active() -> bool:
    try:
        return cfg.credential_store_backend() == "platform"
    except Exception:  # noqa: BLE001 - ownership metadata is best-effort
        return False


def _record_macos_owner_after_write(*, keyring_ok: bool) -> None:
    """Record a canonical app write, or invalidate a stale ownership claim."""
    if sys.platform != "darwin":
        return
    identity = _macos_app_identity_token()
    if keyring_ok and identity and _platform_credential_store_active():
        _write_macos_owner(identity)
    else:
        # A direct Python/dev write creates an ACL for that process, not for the
        # installed app. Keeping an older app stamp would suppress migration.
        _remove_macos_owner()


def _adopt_legacy_macos_keychain_item(key: str) -> None:
    """Re-create one readable legacy item under the canonical app identity.

    The first successful legacy read is the one unavoidable user approval.
    Re-saving the same value makes the current stable app the item's creator,
    so subsequent launches no longer ask. The attribute-only existence probe
    prevents an environment/file seed from being promoted into Keychain.
    """
    identity = _macos_app_identity_token()
    if (
        identity is None
        or _read_macos_owner() == identity
        or not _platform_credential_store_active()
        or not _macos_keychain_item_exists()
    ):
        return
    if not cfg.set_secret(KEYRING_SLOT, key):
        logger.warning("Could not migrate the legacy Control key to the stable macOS app identity.")
        return
    if _platform_credential_store_active() and _write_macos_owner(identity):
        logger.info("Migrated the legacy Control key to the stable macOS app identity.")


def _seed_file() -> Path:
    """Owner-only copy of the operator's seed, for this account's CLI.

    The second line is the process id of the app that was started with it.
    """
    return control_key_file().with_name(_SEED_FILE_NAME)


def _seed_file_in_use() -> bool:
    """Whether the app that wrote the seed file still runs beside this one.

    It must be older than the file: after a restart the number is another program's.
    """
    import psutil

    try:
        path = _seed_file()
        pid = int(path.read_text(encoding="utf-8").splitlines()[1])
        return bool(psutil.Process(pid).create_time() < path.stat().st_mtime)
    except (OSError, ValueError, IndexError, psutil.Error):  # nobody to be found
        return False


def _replaced_seed_file() -> Path:
    """Holds the hash of every seed whose key was replaced in the app, one per line."""
    return control_key_file().with_name(_REPLACED_SEED_FILE_NAME)


def _seed_hash(seed: str) -> str:
    return hashlib.sha256(seed.encode("utf-8", "surrogatepass")).hexdigest()


def _replaced_seeds() -> list[str]:
    return (_read_key_at(_replaced_seed_file()) or "").split()


def _read_key_at(path: Path) -> str | None:
    try:
        if path.is_file():
            value = path.read_text(encoding="utf-8").strip()
            return value or None
    except OSError:
        pass
    return None


def _read_file_key() -> str | None:
    return _read_key_at(control_key_file())


def _write_file_key(key: str, path: Path | None = None) -> bool:
    tmp_path: Path | None = None
    committed = False
    try:
        path = path or control_key_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp")
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, stat.S_IRUSR | stat.S_IWUSR)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(key)
        if os.name == "posix":
            os.chmod(tmp_path, stat.S_IRUSR | stat.S_IWUSR)  # 0600 even under permissive umask
        os.replace(tmp_path, path)
        committed = True
        return True
    except OSError:
        return False
    finally:
        if not committed and tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _env_key() -> str:
    """The operator's seed: environment, its copy from this server's start, or ``.env``."""
    copied = _env_seed or (_read_key_at(_seed_file()) or "").partition("\n")[0]
    value = os.environ.get(ENV_VAR, "").strip() or copied
    if value or os.environ.get("JARVIS_PREVIEW_SLOT"):  # a preview reads no saved secret
        return value
    dotenv = cfg._read_dotenv_map(cfg.PROJECT_ROOT / ".env")
    return next((dotenv[name].strip() for name in accepted_names(ENV_VAR) if name in dotenv), "")


def with_env_seed(env: dict[str, str]) -> dict[str, str]:
    """``env`` with the seed this process took out of its own, for a restart of the app."""
    return env | ({ENV_VAR: _env_seed} if _env_seed else {})


def boot_control_key() -> str | None:
    """The key this start of the app runs with, ``None`` when there is none yet.

    Every child process inherits ``os.environ``, so an operator's seed is taken out
    of it. This account's CLI finds it in an owner-only file instead, which a start
    without the variable removes: dropping or changing the seed takes effect. A second
    app on the same folder shares the seed of one that still runs, until that one ends.
    """
    global _env_seed, _seed_is_borrowed
    with _control_key_lock:
        seed = os.environ.pop(ENV_VAR, "").strip()
        if seed:
            _env_seed = seed
            if not _write_file_key(f"{seed}\n{os.getpid()}", _seed_file()):
                logger.warning("The Control key seed could not be stored for the local CLI.")
        elif _env_seed is None and _seed_file().exists():
            _clear_control_key_cache()
            _seed_is_borrowed = _seed_file_in_use()
            if _seed_is_borrowed:
                logger.info("Another app here runs with %s: its key is shared.", ENV_VAR)
            else:
                try:
                    _seed_file().unlink()
                except OSError:
                    logger.warning("The earlier Control key seed stays on disk.", exc_info=True)
        key = get_control_key()
        if seed and key and seed != key:
            logger.warning(
                "%s is not the Control key in use: it was replaced in the app, or the "
                "system's credential store holds another key. A new value takes effect.",
                ENV_VAR,
            )
        return key


def _store(key: str) -> None:
    """Persist ``key``. Keyring is authoritative; the file is the headless
    fallback. CHECK the keyring return — it lies (returns False) on a VPS.

    If the keyring succeeds but a stale file copy exists (from an earlier
    headless boot), keep it in sync so the old key cannot resurrect on reboot.
    """
    keyring_ok = cfg.set_secret(KEYRING_SLOT, key)
    if not keyring_ok:
        _write_file_key(key)
    elif control_key_file().exists():
        _write_file_key(key)
    _record_macos_owner_after_write(keyring_ok=keyring_ok)
    _remember(key)


def _remember(key: str) -> None:
    """Keep ``key`` as the active one, masked in every log wherever it was found.

    The store only knows what lies in it, not an operator's seed or the protected file.
    """
    global _cached_control_key, _cached_secret_revision
    hold_secret(f"{KEYRING_SLOT}#active", key)
    _cached_control_key = key
    _cached_secret_revision = cfg.secret_revision(KEYRING_SLOT)


def _read_store_key() -> str | None:
    """The shared store alone, its protected-file fallback included.

    ``env_fallback=""``: by default the store falls back to this slot's variable,
    which would put the operator's seed before a key that replaced it.
    """
    return cfg.get_secret(KEYRING_SLOT, env_fallback="")


def _letters_of(value: str | None) -> str:
    """``value`` without what an env file adds: quotes, blanks, invisible characters."""
    return re.sub(r"\W", "", value or "").strip("_")


def is_control_key(value: str | None) -> bool:
    """Whether ``value`` can be a key: neither empty nor a public example, however written."""
    letters = _letters_of(value)
    return bool(letters) and letters not in PUBLIC_EXAMPLE_KEYS


def _candidates() -> Iterator[tuple[str | None, bool]]:
    """Every value there is, the first one that is a key counts; with "from the store"."""
    stored = _read_store_key()
    file = cfg._FileCredStore()
    from_file = file.get(cfg.KEYRING_SERVICE, KEYRING_SLOT) or (
        any(file.get(service, KEYRING_SLOT) for service in cfg.LEGACY_KEYRING_SERVICES)
        and cfg.stored_secret(KEYRING_SLOT)[1]  # reads the OS store again: only when needed
    )
    # As for every credential, the environment is before a copy in the protected file.
    if not stored or from_file:
        seed = _env_key()
        if seed and _seed_hash(seed) not in _replaced_seeds():
            yield seed, False
    yield stored, True
    yield _read_file_key(), False
    yield _env_key(), False


def get_control_key() -> str | None:
    """The active key. Order: keyring -> env seed -> 0600 file; a replaced seed is last.

    The shipped ``docker-compose.yml`` placeholder (``SHIPPED_PLACEHOLDER_KEY``)
    is never returned as a real key, no matter which layer it was found in —
    it is treated exactly as if that layer held nothing, and resolution keeps
    falling through the chain.
    """
    global _cached_control_key, _cached_secret_revision
    with _control_key_lock:
        if _seed_is_borrowed and not _seed_file_in_use():
            # The app that was started with the seed has ended, for instance the server
            # this one replaces: what a start without the variable does is due now.
            _clear_control_key_cache()
            return ensure_control_key()
        revision = cfg.secret_revision(KEYRING_SLOT)
        if _cached_control_key is not None and _cached_secret_revision == revision:
            return _cached_control_key

        saw_placeholder = False
        for found, from_store in _candidates():
            # Every client sends the key without padding, so padding is never part of it.
            value = (found or "").strip()
            if not is_control_key(value):
                saw_placeholder = saw_placeholder or _letters_of(value) in PUBLIC_EXAMPLE_KEYS
                continue
            if from_store:
                _adopt_legacy_macos_keychain_item(value)
            # Migration is itself a secret write, so the revision is captured
            # after it finishes rather than the pre-read value above.
            _remember(value)
            return value

        _cached_control_key = None
        _cached_secret_revision = -1
        if saw_placeholder:
            _warn_shipped_placeholder_once()
        return None


def ensure_control_key() -> str:
    """Return the existing key, or generate + persist one. Idempotent.

    Call ONCE before the FastAPI app is created so the key exists by the time an
    agent hits ``/api/control/*``. Never silently regenerates an existing key —
    that would lock out every agent that cached it (and an operator-supplied env
    seed is respected, not overwritten).
    """
    with _control_key_lock:
        existing = boot_control_key()
        if existing:
            return existing
        key = generate_control_key()
        _store(key)
        return key


def _replace_key_everywhere(key: str) -> str:
    """Overwrite the active key in keyring AND file; fail loudly when it would not last.

    The single-key model means writing the new value invalidates the old (no
    separate revocation list). The file copy is overwritten too so a stale file
    cannot resurrect the previous key on the next boot, and the operator's seed is
    noted as replaced: it is still in the environment of that boot.
    """
    with _control_key_lock:
        seed = _env_key()
        keyring_ok = cfg.set_secret(KEYRING_SLOT, key)
        # The store is read before the file: one that kept the old key would bring
        # it back on the next start.
        lasts = keyring_ok or _read_store_key() in (None, "", key)
        lasts = lasts and (_write_file_key(key) or keyring_ok)
        if lasts and seed:
            seeds = "\n".join(dict.fromkeys([*_replaced_seeds(), _seed_hash(seed)]))
            if not _write_file_key(seeds, _replaced_seed_file()):
                lasts = _platform_credential_store_active()  # read before the seed anyway
        if not lasts:
            # Returning the key would lock out the caller: the NEXT start reads the
            # OLD key, so verify() of the just-returned key fails. Fail loudly
            # instead — the old key stays.
            raise RuntimeError(
                "Control key replacement failed: the credential store kept the "
                "previous key, or no store accepted the new one. The previous key "
                "remains active."
            )
        _record_macos_owner_after_write(keyring_ok=keyring_ok)
        _remember(key)
        return key


def rotate_control_key() -> str:
    """Generate a NEW random key, overwrite the old one everywhere, return it."""
    return _replace_key_everywhere(generate_control_key())


def validate_custom_control_key(value: str) -> str:
    """Return the trimmed user-chosen key or raise ``ControlKeyValidationError``.

    The messages are user-facing (surfaced verbatim by the UI/CLI), so they
    state the exact rule that failed.
    """
    candidate = (value or "").strip()
    if len(candidate) < MIN_CUSTOM_KEY_LENGTH:
        raise ControlKeyValidationError(
            f"The control key must be at least {MIN_CUSTOM_KEY_LENGTH} characters long."
        )
    if len(candidate) > MAX_CUSTOM_KEY_LENGTH:
        raise ControlKeyValidationError(
            f"The control key must be at most {MAX_CUSTOM_KEY_LENGTH} characters long."
        )
    if not _CUSTOM_KEY_RE.fullmatch(candidate):
        raise ControlKeyValidationError(
            "The control key may only contain letters, digits, and . _ ~ - "
            "(no spaces) so it works as an HTTP Bearer token."
        )
    if not is_control_key(candidate):  # the next start would not take it either
        raise ControlKeyValidationError(
            "The control key needs letters or digits and cannot be the publicly "
            "shipped placeholder key."
        )
    return candidate


def set_control_key(value: str) -> str:
    """Persist a user-chosen key as the active control key and return it.

    Validation is fail-closed (``ControlKeyValidationError``); persistence
    mirrors :func:`rotate_control_key` — the old key stays active if the new one
    would not outlast a restart.
    """
    return _replace_key_everywhere(validate_custom_control_key(value))


def verify_control_key(presented: str | None) -> bool:
    """Constant-time comparison of a presented key against the stored one."""
    if not presented:
        return False
    stored = get_control_key()
    if not stored:
        return False
    # As bytes: ``compare_digest`` raises on text with a non-ASCII character.
    return secrets.compare_digest(
        presented.encode("utf-8", "surrogatepass"), stored.encode("utf-8", "surrogatepass")
    )


_TURN_KEY_PREFIX = "jturn_"


#: In the place of the turn in a :func:`turn_key`: a coding thread's key to the one tool that
#: opens other coding agents, while any turn of it runs. The thread's signed name, which has no
#: turn and stands on command lines, is no key.
OPENS_AGENTS = "open-agents"


def turn_key(control_key: str, session_id: str, turn_id: str) -> str:
    """A key for the tools of one chat turn, for a file inside a project folder.

    The control key must not lie there: an agent commits or copies what is in its
    folder. This one opens the tools surface alone, while that turn runs
    (``mcp_server_routes``). It is derived, not stored, so it still fits a turn
    that outlived an app restart, and ends with the control key.
    """
    name = base64.urlsafe_b64encode(json.dumps([session_id, turn_id]).encode()).decode()
    mac = hmac.new(control_key.encode(), name.encode(), hashlib.sha256).hexdigest()
    return f"{_TURN_KEY_PREFIX}{name.rstrip('=')}.{mac}"


def is_turn_key(key: str | None) -> bool:
    """Whether ``key`` has the form of a :func:`turn_key`; :func:`turn_of_key` checks it."""
    return bool(key) and str(key).startswith(_TURN_KEY_PREFIX)


def turn_of_key(presented: str | None) -> tuple[str, str] | None:
    """The ``(session, turn)`` a valid :func:`turn_key` was made for, else ``None``."""
    stored = get_control_key()
    if not stored or not presented or not presented.startswith(_TURN_KEY_PREFIX):
        return None
    name = presented.removeprefix(_TURN_KEY_PREFIX).partition(".")[0]
    try:
        session_id, turn_id = json.loads(base64.urlsafe_b64decode(name + "=" * (-len(name) % 4)))
        expected = turn_key(stored, session_id, turn_id)
    except (ValueError, TypeError):  # not a key this app made
        return None
    matches = secrets.compare_digest(
        presented.encode("utf-8", "surrogatepass"), expected.encode()
    )
    return (session_id, turn_id) if matches else None
