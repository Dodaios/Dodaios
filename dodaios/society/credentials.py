"""Credentials an agent asked the person for: stored safely, never shown to the agent.

An agent that needs a token (a GitHub token, a Discord bot token, an API key
for a service it scripts against) asks with ``society_request_credential``.
The person pastes the value into a secure field in the chat; it goes straight
from that field to the OS credential store through ``set_secret`` and never
enters the chat log, the event stream, a prompt or a tool result.

What the agent gets is the NAME: the value is set as the environment variable
``<ENV>`` only in the commands it runs through ``society_shell``, which reads
the store on every call (a credential saved mid-turn works in the very next
command) and masks the value in the command's output BEFORE the model reads
it. A CLI seat's own process never receives a credential: its own shell tool
would hand ``printenv`` straight to the model, and a provider key there could
move a subscription seat onto paid billing.

Masking (``redact``) covers the plain value and its common encodings (base64,
URL encoding). It protects against an accidental print, not an agent set on
exfiltrating the value; every chat event of the agent is masked the same way.

The index file per agent holds names, labels and timestamps only; the values
live in the credential store under ``society_credential.<agent>.<ENV>``.
"""

from __future__ import annotations

import asyncio
import base64
import html
import json
import logging
import os
import re
import threading
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol
from urllib.parse import urlsplit

from dodaios.core.credential_file import unreadable_copy, why_not_deleted, why_not_saved
from dodaios.core.redact import public_slot

log = logging.getLogger(__name__)

__all__ = [
    "OsSecrets",
    "SecretStore",
    "CredentialError",
    "CredentialInfo",
    "CredentialVault",
    "LoginInfo",
    "MAX_VALUE_CHARS",
    "SECRET_KINDS",
    "login_key",
    "login_patterns",
    "login_site",
    "only_front_page",
    "printed",
    "secret_kind",
    "sign_in_page",
    "validate_env_name",
]

#: A pasted secret longer than this is a file, not a token.
MAX_VALUE_CHARS: Final[int] = 16_384

#: What a stored secret is, for the vault's list and the card's icon. Only a
#: private key may span several lines (a PEM block); every other kind is one line.
SECRET_KINDS: Final[tuple[str, ...]] = (
    "api_key",
    "token",
    "client_id",
    "client_secret",
    "password",
    "connection_string",
    "webhook_url",
    "private_key",
    "other",
)
_MULTILINE_KINDS: Final[frozenset[str]] = frozenset({"private_key"})
#: A short note the owner keeps beside a secret ("for the PR checks").
MAX_NOTE_CHARS: Final[int] = 300

#: Shorter values are never scrubbed from text: "1234" would eat every number.
_MIN_REDACT_CHARS: Final[int] = 6

#: How long a store that refused is not asked again: it may open a dialog each time.
_RETRY_S: Final[float] = 30.0
_LOCKED: Final[str] = (
    "{} cannot be read: unlock the system's password store, or save it again or delete it "
    "in the vault"
)
_DAMAGED: Final[str] = (
    "the list of stored credentials is damaged: save a credential again in the vault"
)

_ENV_NAME: Final[re.Pattern[str]] = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")

#: Names the shell, a language runtime or the app itself depends on: refused outright.
_RESERVED_NAMES: Final[frozenset[str]] = frozenset(
    {
        "APPDATA", "BASHOPTS", "CDPATH", "COMSPEC", "ENV", "GCONV_PATH", "HOME", "HOMEDRIVE",
        "HOMEPATH", "IFS", "LANG", "LOCALAPPDATA", "NODE_OPTIONS", "NODE_PATH", "PATH", "PATHEXT",
        "PERL5LIB", "PERL5OPT", "PROGRAMDATA", "PROGRAMFILES", "PROMPT_COMMAND", "PS4",
        "PSMODULEPATH", "PWD", "PYTHONHOME", "PYTHONIOENCODING", "PYTHONPATH", "PYTHONSTARTUP",
        "RUBYLIB", "RUBYOPT", "SHELL", "SHELLOPTS", "SYSTEMDRIVE", "SYSTEMROOT", "TEMP", "TERM",
        "TMP", "TMPDIR", "USER", "USERNAME", "USERPROFILE", "WINDIR", "ZDOTDIR",
    }
)
#: The app reads each of its names in both spellings (``dodaios.core.env_prefix``).
_RESERVED_PREFIXES: Final[tuple[str, ...]] = (
    "JARVIS", "DODAIOS", "BASH_", "DYLD_", "GIT_CONFIG", "GLIBC_", "LD_",
)

_SLOT_PREFIX: Final[str] = "society_credential"
_SAFE_ID: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9_.-]")


class SecretStore(Protocol):
    """Where the values live: the OS credential store in the app, a dict in tests."""

    def get(self, slot: str) -> str | None: ...

    def set(self, slot: str, value: str) -> bool: ...

    def delete(self, slot: str) -> bool: ...

    def refuses(self, slots: Sequence[str]) -> bool:
        """A locked store: ``get`` found nothing, which does not mean nothing is there."""
        ...


class OsSecrets:
    """``dodaios.core.config``'s keyring → file-fallback store (AGENTS.md: get_secret only)."""

    def get(self, slot: str) -> str | None:
        from dodaios.core.config import get_secret

        # "" turns off the ENV/.env fallback: only this slot's own value counts.
        return get_secret(slot, "")

    def set(self, slot: str, value: str) -> bool:
        from dodaios.core.config import set_secret

        return set_secret(slot, value)

    def delete(self, slot: str) -> bool:
        from dodaios.core.config import delete_secret

        # A file nobody can read or change must not keep the row for good: the routes name it.
        return delete_secret(slot) or unreadable_copy(slot) is not None

    def refuses(self, slots: Sequence[str]) -> bool:
        from dodaios.core.secret_reads import secret_reads_refused

        return secret_reads_refused(slots)


class CredentialError(ValueError):
    """A safe, user-facing reason for a failed credential submission."""

    def __init__(self, message: str, *, code: str = "invalid_token") -> None:
        super().__init__(message)
        self.code = code


def secret_kind(raw: Any) -> str:
    """``raw`` as one of ``SECRET_KINDS``; anything unknown is ``other``."""
    kind = str(raw or "").strip().casefold().replace("-", "_").replace(" ", "_")
    return kind if kind in SECRET_KINDS else "other"


def normalize_value(value: str, *, kind: str = "") -> str:
    """Reject malformed input before validation or storage, without echoing it.

    A private key keeps its line breaks (a PEM block); every other secret is one line.
    """
    value = value.strip()
    if not value:
        raise CredentialError("Enter the credential before saving.")
    if len(value) > MAX_VALUE_CHARS:
        raise CredentialError("The credential is too long.")
    allowed = {"\n", "\r", "\t"} if kind in _MULTILINE_KINDS else set()
    if any((ord(ch) < 32 or ord(ch) == 127) and ch not in allowed for ch in value):
        raise CredentialError("A credential must be a single line without control characters.")
    return value


#: A Discord bot token: the bot's id, a timestamp and a signature. No other service's key
#: looks like it, so only such a value is ever sent to Discord.
_DISCORD_TOKEN: Final[re.Pattern[str]] = re.compile(r"[\w-]{18,40}\.[\w-]{4,10}\.[\w-]{20,}", re.A)


async def validate_token(env: str, value: str, *, label: str = "") -> None:
    """Check identifiable Discord tokens only at the fixed, official endpoint.

    Other credentials receive local input validation; arbitrary service names
    and descriptions can never select a URL or send credentials elsewhere.
    """
    import httpx

    value = normalize_value(value)
    named = "DISCORD" in env.split("_") and "TOKEN" in env.split("_")
    if not _DISCORD_TOKEN.fullmatch(value):
        if named:
            raise CredentialError(
                "This is not a Discord bot token. Paste only the token from the Bot page in the "
                "Developer Portal, without an authorization prefix."
            )
        return
    if not named and not ("discord" in label.casefold() and "token" in label.casefold()):
        return
    try:
        # One user-triggered validation, no retry, redirect, paid generation or
        # token in the URL. A context-managed client closes its resources.
        async with asyncio.timeout(12):
            async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
                response = await client.get(
                    "https://discord.com/api/v10/users/@me",
                    headers={"Authorization": f"Bot {value}"},
                )
    except (TimeoutError, httpx.TimeoutException):
        raise CredentialError(
            "Discord did not respond in time. Please try saving again.",
            code="validation_timeout",
        ) from None
    except httpx.RequestError:
        raise CredentialError(
            "Discord could not be reached. Check your connection and try again.",
            code="network_error",
        ) from None
    if response.status_code in {401, 403}:
        raise CredentialError("Discord rejected this bot token. Check it or create a new one.")
    if response.status_code != 200:
        raise CredentialError(
            "Discord could not validate the token right now. Please try again later.",
            code="network_error",
        )
    try:
        user = response.json()
    except ValueError:
        raise CredentialError(
            "Discord returned an unreadable response. Please try again.", code="network_error",
        ) from None
    if not isinstance(user, dict) or not user.get("id") or user.get("bot") is not True:
        raise CredentialError("Use a Discord bot token from the Bot page in the Developer Portal.")


async def save_requested_credential(
    agent_id: str, env: str, value: str, *, label: str = "", kind: str = "",
    note: str | None = None,
) -> None:
    """The shared validation and storage path for new and restored fields."""
    validate_env_name(env)
    value = normalize_value(value, kind=secret_kind(kind) if kind else "")
    vault = current_vault()
    if vault is None:
        raise CredentialError(
            "The credential store is unavailable. Please try again shortly.", code="storage_failed",
        )
    await validate_token(env, value, label=label)
    await asyncio.to_thread(
        vault.store, agent_id, env, value, label=label, kind=kind, note=note,
    )


async def save_requested_login(
    agent_id: str, key: str, raw: str, *, url: str, label: str = "",
) -> None:
    """Store the two values the login form sent as one JSON object."""
    try:
        body = json.loads(raw)
    except (TypeError, ValueError):
        raise CredentialError("Enter the username or email and the password.") from None
    if not isinstance(body, dict):
        raise CredentialError("Enter the username or email and the password.")
    vault = current_vault()
    if vault is None:
        raise CredentialError(
            "The credential store is unavailable. Please try again shortly.", code="storage_failed",
        )
    await asyncio.to_thread(
        vault.store_login, agent_id, key, body.get("username"), body.get("password"),
        url=url, label=label,
    )


def validate_env_name(raw: Any) -> str:
    """The environment variable name ``raw`` asks for, or ``CredentialError``."""
    name = str(raw or "").strip()
    if not _ENV_NAME.fullmatch(name):
        raise CredentialError(
            "env must be an UPPER_SNAKE_CASE environment variable name such as GITHUB_TOKEN"
        )
    if name in _RESERVED_NAMES or name.startswith(_RESERVED_PREFIXES):
        raise CredentialError(f"{name} is reserved for the system and cannot hold a credential")
    return name


def printed(value: str) -> re.Pattern[str]:
    """``value`` as a command, an address, a page or a log line writes it.

    Each character that is no letter or digit may stand for itself or be escaped for a web
    address, a page, JSON or a shell (``%2F``, ``&amp;``, ``\\u0026``, ``\\&``), white space may
    be any other, a line may end anywhere, and base64 may be wrapped into lines, as ``base64``
    prints it, or be part of a longer text (``user:token``).
    """
    raw = value.encode("utf-8")
    forms = []
    if len(value) >= _MIN_REDACT_CHARS:
        chars = []
        for char in " ".join(value.split()):  # one run of white space, however long
            if char == " ":
                chars.append(r"(?:\s|\\[nrt ]|\+|(?i:%20|%0[ad]|&#(?:32|x20);))+")
            elif char.isascii() and char.isalnum():
                chars.append(char)
            else:
                point, percent = ord(char), "".join(f"%{b:02x}" for b in char.encode("utf-8"))
                also = {html.escape(char), json.dumps(char)[1:-1], f"\\u{point:04x}", percent}
                also |= {"'\"'\"'", "'\\''"} if char == "'" else set()
                chars.append(
                    rf"(?:\\{{0,4}}{re.escape(char)}|(?i:{'|'.join(map(re.escape, sorted(also)))}"
                    rf"|&#0*{point};|&#x0*{point:x};))"
                )
        forms.append(r"(?:\\?\r?\n)?".join(chars))
    for lead in range(3):  # where in a group of three bytes the value starts
        padded = b"\0" * lead + raw
        code, line = (base64.b64encode(data).decode("ascii") for data in (padded, padded + b"\n"))
        end = 8 * len(padded) // 6
        # Without the characters the neighbours share; a line ends between groups of four.
        groups = [code[max(i, -(-8 * lead // 6)) : min(i + 4, end)] for i in range(0, end, 4)]
        if len("".join(groups)) >= _MIN_REDACT_CHARS:
            body = r"(?:\s|\\n)*".join(
                g.replace("+", "[+-]").replace("/", "[/_]") for g in groups if g
            )
            last = re.escape(code[end : end + 1].strip("=") + line[end : end + 1])
            forms.append(rf"{body}(?:[\w+/-]{{0,3}}={{1,2}}|[{last}]K?)?")
    return re.compile("|".join(forms) or r"(?!)", re.I if "@" in value else 0)


def _masks_for(
    loaded: Mapping[str, str], logins: Mapping[str, tuple[str, str]]
) -> list[tuple[str, re.Pattern[str], str]]:
    """What to mask: the value, how it may be printed, and the name shown in its place."""
    secrets = [(value, env) for env, value in loaded.items()]
    for key, (username, password) in logins.items():
        if username_is_private(username):
            secrets.append((username, f"{key} username"))
        secrets.append((password, f"{key} password"))
    return [(value, printed(value), name) for value, name in secrets]


#: A login's key names its browser placeholders: ``<secret>reddit_password</secret>``.
_LOGIN_KEY: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_LOGIN_SLOT_PREFIX: Final[str] = "society_login"
MAX_LOGIN_FIELD_CHARS: Final[int] = 1024


def login_key(raw: Any) -> str:
    """``raw`` (a label such as "Hacker News") as a placeholder key (``hacker_news``)."""
    key = re.sub(r"[^a-z0-9]+", "_", str(raw or "").casefold()).strip("_")
    if key and not key[0].isalpha():
        key = f"site_{key}"
    key = key[:40].rstrip("_")
    if not _LOGIN_KEY.fullmatch(key):
        raise CredentialError("site must name the website, e.g. 'Reddit' or 'Hacker News'")
    return key


def login_site(raw: Any) -> tuple[str, str]:
    """The sign-in page ``raw`` as ``(https URL, registrable domain)``.

    The domain decides where the browser may type the login: the site itself
    and its subdomains, over HTTPS only, never another tenant of the platform
    that hosts it (``public_suffix``). Anything that is not a public web
    address (an IP, localhost, another scheme) is refused.
    """
    from .public_suffix import OWN_SIGN_IN, site_of

    text = str(raw or "").strip()
    if text and "://" not in text:
        text = f"https://{text}"
    parts = urlsplit(text)
    host = (parts.hostname or "").casefold().rstrip(".")
    if parts.scheme not in {"https", "http"} or not host or "." not in host:
        raise CredentialError("url must be the website's address, e.g. https://www.reddit.com")
    labels = host.split(".")
    # A browser reads a host that ends in a number, also ``0x7f.0.0.1``, as an IP address.
    if re.fullmatch(r"\d+|0x[0-9a-f]*|localhost|localdomain", labels[-1]) or not all(
        re.fullmatch(r"[a-z0-9-]{1,63}", label) for label in labels
    ):
        raise CredentialError("url must be a website's domain name, not an IP address")
    plain, path = host.removeprefix("www."), parts.path or "/"
    domain = plain if plain in OWN_SIGN_IN else site_of(host)
    if domain is None and path != "/":  # the platform's own sign-in page (``carrd.co/login``)
        domain = host
    if domain is None:
        raise CredentialError(
            "url must name one website, not a shared platform or country domain. To sign in to the "
            "platform itself, enter the address of the page with the password field"
        )
    return f"https://{host}{path}"[:300], domain


def only_front_page(url: str) -> bool:
    """Whether ``url`` is just the front page of a site that rents out names below its own.

    A login for it is bound to that one host, and the form is often on another host of the
    site (``admin.typeform.com``).
    """
    from .public_suffix import OWN_SIGN_IN, rents_out_names

    parts = urlsplit(url)
    host = (parts.hostname or "").removeprefix("www.")
    return parts.path in ("", "/") and host not in OWN_SIGN_IN and rents_out_names(host)


def sign_in_page(raw: Any) -> tuple[str, str]:
    """:func:`login_site` for a login that is being set up, where the address can still change."""
    url, domain = login_site(raw)
    if only_front_page(url):
        raise CredentialError(
            f"Other people have pages below {domain.removeprefix('www.')}, so this login works on "
            "one address only. Enter the address of the page with the password field."
        )
    return url, domain


def login_patterns(domain: str) -> tuple[str, ...]:
    """browser-use's patterns: the domain and its subdomains, HTTPS only.

    A site that rents out names below its own is held to its one host. A tenant of a platform
    may have to sign in at the platform's own address, where nobody else's page stands.
    """
    from .public_suffix import OWN_SIGN_IN, rents_out_names

    platform = domain if domain in OWN_SIGN_IN else domain.partition(".")[2]
    own = () if platform == domain else (domain if rents_out_names(domain) else f"*.{domain}",)
    return (*own, platform, f"www.{platform}") if platform in OWN_SIGN_IN else own


def username_is_private(username: str) -> bool:
    """An email address or a phone, customer or account number is private; a site
    username is public on its own profile.

    A public username is shown to the agent and typed as it is: hiding it
    would mask every mention of that name (often the project's own name) in
    the chat and in every page the browser reads.
    """
    return "@" in username or not any(char.isalpha() for char in username)


def _login_field(value: Any, what: str, *, strip: bool) -> str:
    text = str(value if isinstance(value, str) else "")
    if strip:
        text = text.strip()
    if not text.strip():
        raise CredentialError(f"Enter the {what} before saving.")
    if len(text) > MAX_LOGIN_FIELD_CHARS:
        raise CredentialError(f"The {what} is too long.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise CredentialError(f"The {what} must be a single line without control characters.")
    return text


@dataclass(frozen=True, slots=True)
class LoginInfo:
    """A website login the agent may use in its browser: never the values."""

    key: str
    label: str
    url: str
    domain: str
    created_ms: int
    updated_ms: int

    @property
    def placeholders(self) -> tuple[str, str]:
        return (f"{self.key}_username", f"{self.key}_password")

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "url": self.url,
            "domain": self.domain,
            "created_ms": self.created_ms,
            "updated_ms": self.updated_ms,
        }


@dataclass(frozen=True, slots=True)
class CredentialInfo:
    """What the index knows about one stored credential: never its value."""

    env: str
    label: str
    created_ms: int
    updated_ms: int
    #: One of ``SECRET_KINDS``; rows written before kinds existed read as ``other``.
    kind: str = "other"
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "env": self.env,
            "label": self.label,
            "created_ms": self.created_ms,
            "updated_ms": self.updated_ms,
            "kind": self.kind,
        }
        if self.note:
            body["note"] = self.note
        return body


class CredentialVault:
    """Per-agent credentials: names in ``<root>/<agent>.json``, values in the store."""

    def __init__(self, root: Path, secrets: SecretStore | None = None) -> None:
        self._root = Path(root)
        self._secrets: SecretStore = secrets or OsSecrets()
        self._lock = threading.Lock()
        #: Values by agent, loaded once per process for scrubbing and env building.
        self._values: dict[str, dict[str, str]] = {}
        #: Website logins by agent and key: (username, password).
        self._logins: dict[str, dict[str, tuple[str, str]]] = {}
        #: (value, pattern, name) per agent, longest value first, so a longer secret
        #: that contains a shorter one is masked whole.
        self._masks: dict[str, list[tuple[str, re.Pattern[str], str]]] = {}
        #: What was replaced or deleted since the start: a command that still runs, or
        #: ran before, may print it.
        self._former: dict[str, list[tuple[str, re.Pattern[str], str]]] = {}
        #: The end of a streamed text that is not shown yet, with the message it belongs to.
        self._held: dict[str, tuple[str, str]] = {}
        #: Agents whose store refused a read: when it is asked again, and for what.
        self._ask_again: dict[str, float] = {}
        self._refused: dict[str, list[str]] = {}
        #: Agents of whose values none could be read, and why.
        self._unreadable: dict[str, str] = {}
        #: Bumped by every store/delete: a load that raced one is discarded.
        self._generation = 0

    # ------------------------------------------------------------- index

    def _index_path(self, agent_id: str) -> Path:
        # The name keeps no separator, but the joined path is still checked to
        # stay inside the vault: an agent id must never address another file.
        root = os.path.normpath(os.path.abspath(self._root))
        path = os.path.normpath(os.path.join(root, f"{_SAFE_ID.sub('_', agent_id)}.json"))
        if not path.startswith(root + os.sep):
            raise ValueError("Agent credential index escapes the vault")
        return Path(path)

    def _read_raw(self, agent_id: str) -> dict[str, Any] | None:
        """The index as it stands on disk; ``None`` when it cannot be read."""
        path = self._index_path(agent_id)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:  # An agent without saved credentials has no index yet.
            return {}
        except (OSError, ValueError):
            log.warning("society credentials: unreadable index %s", path, exc_info=True)
            return None
        return raw if isinstance(raw, dict) else None

    def _read_logins(self, agent_id: str) -> dict[str, LoginInfo]:
        rows: dict[str, LoginInfo] = {}
        for entry in (self._read_raw(agent_id) or {}).get("logins", []):
            if not isinstance(entry, dict):
                continue
            key = str(entry.get("key") or "")
            domain = str(entry.get("domain") or "")
            if not _LOGIN_KEY.fullmatch(key) or not domain:
                continue
            url = str(entry.get("url") or "")[:300]
            try:
                bound = login_site(url)[1]
            except CredentialError:  # An address the rules refuse today keeps its site.
                bound = domain
            if bound.endswith(f".{domain}"):
                domain = bound  # Saved before its platform was listed here.
            rows[key] = LoginInfo(
                key=key,
                label=str(entry.get("label") or "")[:120],
                url=url,
                domain=domain[:253],
                created_ms=int(entry.get("created_ms") or 0),
                updated_ms=int(entry.get("updated_ms") or 0),
            )
        return rows

    def _read_index(self, agent_id: str) -> dict[str, CredentialInfo]:
        raw = self._read_raw(agent_id) or {}
        rows: dict[str, CredentialInfo] = {}
        for entry in raw.get("credentials", []):
            if not isinstance(entry, dict):
                continue
            env = str(entry.get("env") or "")
            if not _ENV_NAME.fullmatch(env):
                continue
            rows[env] = CredentialInfo(
                env=env,
                label=str(entry.get("label") or "")[:120],
                created_ms=int(entry.get("created_ms") or 0),
                updated_ms=int(entry.get("updated_ms") or 0),
                kind=secret_kind(entry.get("kind")),
                note=str(entry.get("note") or "")[:MAX_NOTE_CHARS],
            )
        return rows

    def _write_index(
        self,
        agent_id: str,
        rows: Mapping[str, CredentialInfo] | None = None,
        logins: Mapping[str, LoginInfo] | None = None,
    ) -> None:
        """Write the index; the half not passed is kept as it is on disk."""
        rows = self._read_index(agent_id) if rows is None else rows
        logins = self._read_logins(agent_id) if logins is None else logins
        path = self._index_path(agent_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        body: dict[str, Any] = {"credentials": [rows[name].to_dict() for name in sorted(rows)]}
        if logins:
            body["logins"] = [logins[key].to_dict() for key in sorted(logins)]
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(body, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    @staticmethod
    def _slot(agent_id: str, env: str, kind: str = "") -> str:
        slot = f"{_SLOT_PREFIX}.{_SAFE_ID.sub('_', agent_id)}.{env}"
        return public_slot(slot) if kind == "client_id" else slot

    # ------------------------------------------------------------- public

    def list(self, agent_id: str) -> list[CredentialInfo]:
        with self._lock:
            rows = self._read_index(agent_id)
        return [rows[name] for name in sorted(rows)]

    def has(self, agent_id: str, env: str) -> bool:
        """The value is really there: an index row whose store entry vanished is not."""
        return env in self.values(agent_id)

    def store(
        self, agent_id: str, env: str, value: str, *, label: str = "", kind: str = "",
        note: str | None = None,
    ) -> CredentialInfo:
        """Save ``value`` for ``agent_id`` as ``env``; raises ``CredentialError``.

        ``kind`` and ``note`` left empty keep what an earlier save of ``env`` set.
        """
        env = validate_env_name(env)
        with self._lock:
            previous = self._read_index(agent_id).get(env)
        chosen = secret_kind(kind) if kind else (previous.kind if previous else "other")
        value = normalize_value(value, kind=chosen)
        now = int(time.time() * 1000)
        with self._lock:
            rows = self._read_index(agent_id)
            previous = rows.get(env)
            kept_note = previous.note if previous else ""
            info = CredentialInfo(
                env=env,
                label=(label.strip() or (previous.label if previous else ""))[:120],
                created_ms=previous.created_ms if previous else now,
                updated_ms=now,
                kind=chosen,
                note=(kept_note if note is None else " ".join(note.split()))[:MAX_NOTE_CHARS],
            )
            slot = self._slot(agent_id, env, chosen)
            previous_value: str | None = None
            attempted = False
            try:
                previous_value = self._secrets.get(slot)
                attempted = True
                if not self._secrets.set(slot, value) or self._secrets.get(slot) != value:
                    raise CredentialError(
                        "The credential store could not verify the saved value. Please try again.",
                        code="storage_failed",
                    )
                rows[env] = info
                self._write_index(agent_id, rows)
            except Exception:
                # Neither keyring errors nor their tracebacks are safe: a
                # backend may include the submitted value in its exception.
                if attempted:
                    try:
                        restored = (
                            self._secrets.set(slot, previous_value)
                            if previous_value is not None else self._secrets.delete(slot)
                        )
                        if not restored:
                            log.error("society credentials: rollback failed for %s", env)
                    except Exception:
                        log.error("society credentials: rollback failed for %s", env)
                raise CredentialError(
                    why_not_saved("The credential could not be stored. Please try saving again."),
                    code="storage_failed",
                ) from None
            finally:
                self._forget(agent_id)
        log.info("society credentials: stored %s for %s", env, agent_id)
        return info

    def delete(self, agent_id: str, env: str) -> bool:
        """Forget ``env`` for ``agent_id``; False when it was never stored."""
        with self._lock:
            rows = self._read_index(agent_id)
            if env not in rows:
                return False
            slot = self._slot(agent_id, env)
            if not self._secrets.delete(slot):
                raise CredentialError(
                    why_not_deleted(slot, "the credential store could not delete the value")
                )
            rows.pop(env)
            self._write_index(agent_id, rows)
            self._forget(agent_id)
        log.info("society credentials: deleted %s for %s", env, agent_id)
        return True

    def _forget(self, agent_id: str) -> None:
        """Drop the cached values (caller holds the lock); the next read reloads."""
        self._generation += 1
        self._values.pop(agent_id, None)
        self._logins.pop(agent_id, None)
        self._unreadable.pop(agent_id, None)
        self._ask_again.pop(agent_id, None)
        self._refused.pop(agent_id, None)
        self._keep_masking(agent_id)

    def _keep_masking(self, agent_id: str) -> None:
        """What was known stays masked, whatever the next read finds (caller holds the lock)."""
        former = self._former.setdefault(agent_id, [])
        known = {value for value, _, _ in former}
        former += [
            mask for mask in self._masks.pop(agent_id, [])
            if mask[0] not in known and not mask[2].endswith(" username")
        ]

    def values(self, agent_id: str) -> dict[str, str]:
        """Every stored credential of ``agent_id`` by name (reads the store once)."""
        while True:
            with self._lock:
                if self.is_loaded(agent_id):
                    return dict(self._values[agent_id])
                whole = self._read_raw(agent_id) is not None
                rows = self._read_index(agent_id)
                login_rows = self._read_logins(agent_id)
                generation = self._generation
                refused = self._refused.get(agent_id, [])
            if refused and self._secrets.refuses(refused):  # one question, not one per entry
                with self._lock:
                    self._ask_again[agent_id] = time.monotonic() + _RETRY_S
                    return dict(self._values.get(agent_id, {}))
            loaded = self._load(agent_id, rows)
            logins = self._load_logins(agent_id, login_rows)
            missing = self._missing(agent_id, rows.keys() - loaded, login_rows.keys() - logins)
            masks = _masks_for(loaded, logins)
            with self._lock:
                if generation != self._generation:
                    continue  # a store or delete ran meanwhile: load again
                self._refused[agent_id] = list(missing.values())
                self._unreadable.pop(agent_id, None)
                self._ask_again.pop(agent_id, None)
                if missing or not whole:
                    self._ask_again[agent_id] = time.monotonic() + _RETRY_S
                if not whole or (missing and not loaded and not logins):
                    # What to mask is not known. An entry the store lost, or one among others,
                    # hides nothing: no command got its value since the start.
                    self._unreadable[agent_id] = (
                        _LOCKED.format(", ".join(sorted(missing))) if whole else _DAMAGED
                    )
                    return dict(loaded)
                self._keep_masking(agent_id)
                self._values[agent_id] = loaded
                self._logins[agent_id] = logins
                current = {value for value, _, _ in masks}
                former = (m for m in self._former.get(agent_id, ()) if m[0] not in current)
                self._masks[agent_id] = sorted(
                    [*masks, *former], key=lambda mask: len(mask[0]), reverse=True
                )
                return dict(loaded)

    def _missing(
        self, agent_id: str, envs: Iterable[str], keys: Iterable[str]
    ) -> dict[str, str]:
        """The slots of entries a locked store kept back, by name; none when it lost them."""
        slots = {env: self._slot(agent_id, env) for env in envs}
        slots |= {f"{key} login": self._login_slot(agent_id, key, "password") for key in keys}
        return slots if slots and self._secrets.refuses(list(slots.values())) else {}

    def _load(self, agent_id: str, rows: Mapping[str, CredentialInfo]) -> dict[str, str]:
        loaded: dict[str, str] = {}
        for env, info in rows.items():
            value = self._secrets.get(self._slot(agent_id, env, info.kind))
            if value:
                loaded[env] = value
            else:
                log.warning(
                    "society credentials: %s for %s is missing from the store", env, agent_id
                )
        return loaded

    def _load_logins(
        self, agent_id: str, rows: Mapping[str, LoginInfo]
    ) -> dict[str, tuple[str, str]]:
        loaded: dict[str, tuple[str, str]] = {}
        for key in rows:
            username = self._secrets.get(self._login_slot(agent_id, key, "username"))
            password = self._secrets.get(self._login_slot(agent_id, key, "password"))
            if username and password:
                loaded[key] = (username, password)
            else:
                log.warning("society credentials: login %s for %s is incomplete", key, agent_id)
        return loaded

    @staticmethod
    def _login_slot(agent_id: str, key: str, field: str) -> str:
        slot = f"{_LOGIN_SLOT_PREFIX}.{_SAFE_ID.sub('_', agent_id)}.{key}.{field}"
        return public_slot(slot) if field == "username" else slot

    # ------------------------------------------------------------- logins

    def list_logins(self, agent_id: str) -> list[LoginInfo]:
        with self._lock:
            rows = self._read_logins(agent_id)
        return [rows[key] for key in sorted(rows)]

    def has_login(self, agent_id: str, key: str) -> bool:
        """Both values are really there, not only the index row."""
        self.values(agent_id)
        with self._lock:
            return key in self._logins.get(agent_id, {})

    def store_login(
        self,
        agent_id: str,
        key: str,
        username: Any,
        password: Any,
        *,
        url: str,
        label: str = "",
    ) -> LoginInfo:
        """Save a website login: both values go to the store, the index keeps the site."""
        key = login_key(key)
        site_url, domain = login_site(url)
        user_value = _login_field(username, "username or email", strip=True)
        pass_value = _login_field(password, "password", strip=False)
        now = int(time.time() * 1000)
        with self._lock:
            logins = self._read_logins(agent_id)
            previous = logins.get(key)
            info = LoginInfo(
                key=key,
                label=(label.strip() or (previous.label if previous else key))[:120],
                url=site_url,
                domain=domain,
                created_ms=previous.created_ms if previous else now,
                updated_ms=now,
            )
            slots = {
                self._login_slot(agent_id, key, "username"): user_value,
                self._login_slot(agent_id, key, "password"): pass_value,
            }
            before: dict[str, str | None] = {}
            try:
                for slot, value in slots.items():
                    before[slot] = self._secrets.get(slot)
                    if not self._secrets.set(slot, value) or self._secrets.get(slot) != value:
                        raise CredentialError("unverified", code="storage_failed")
                logins[key] = info
                self._write_index(agent_id, logins=logins)
            except Exception:
                # Never log the exception: a store backend may echo the value.
                for slot, old in before.items():
                    try:
                        if old is not None:
                            self._secrets.set(slot, old)
                        else:
                            self._secrets.delete(slot)
                    except Exception:
                        log.error("society credentials: login rollback failed for %s", key)
                raise CredentialError(
                    why_not_saved("The login could not be stored. Please try saving again."),
                    code="storage_failed",
                ) from None
            finally:
                self._forget(agent_id)
        log.info("society credentials: stored login %s for %s", key, agent_id)
        return info

    def delete_login(self, agent_id: str, key: str) -> bool:
        """Forget a website login; False when it was never stored."""
        with self._lock:
            logins = self._read_logins(agent_id)
            if key not in logins:
                return False
            for field in ("username", "password"):
                slot = self._login_slot(agent_id, key, field)
                if not self._secrets.delete(slot):
                    raise CredentialError(
                        why_not_deleted(slot, "the credential store could not delete the login")
                    )
            logins.pop(key)
            self._write_index(agent_id, logins=logins)
            self._forget(agent_id)
        log.info("society credentials: deleted login %s for %s", key, agent_id)
        return True

    def browser_secrets(self, agent_id: str) -> dict[str, dict[str, str]]:
        """browser-use ``sensitive_data``: each login bound to its own site.

        The browser types a value only on a page of that site; the model sees
        and writes the placeholder names, never the values.
        """
        self.values(agent_id)
        with self._lock:
            values = dict(self._logins.get(agent_id, {}))
            rows = self._read_logins(agent_id)
        out: dict[str, dict[str, str]] = {}
        for key, (username, password) in values.items():
            info = rows.get(key)
            if info is None:
                continue
            user_name, pass_name = info.placeholders
            for pattern in login_patterns(info.domain):
                scoped = out.setdefault(pattern, {})
                scoped[pass_name] = password
                if username_is_private(username):
                    scoped[user_name] = username
        return out

    def login_values(self, agent_id: str, key: str) -> tuple[str, str] | None:
        """``(username, password)`` of one stored login, for the credential broker only."""
        self.values(agent_id)
        with self._lock:
            return self._logins.get(agent_id, {}).get(key)

    def public_username(self, agent_id: str, key: str) -> str | None:
        """The login's username when it is not private, else ``None``."""
        self.values(agent_id)
        with self._lock:
            pair = self._logins.get(agent_id, {}).get(key)
        if pair is None or username_is_private(pair[0]):
            return None
        return pair[0]

    def is_loaded(self, agent_id: str) -> bool:
        """The values are known, and the store is not to be asked again yet."""
        return agent_id in self._values and not self._due(agent_id)

    def _due(self, agent_id: str) -> bool:
        return self._ask_again.get(agent_id, float("inf")) <= time.monotonic()

    def _masks_of(self, agent_id: str) -> Sequence[tuple[str, re.Pattern[str], str]]:
        """What to mask for ``agent_id``; raises while that cannot be said for sure."""
        if self._due(agent_id) or not (agent_id in self._values or agent_id in self._unreadable):
            self.values(agent_id)
        with self._lock:
            why = self._unreadable.get(agent_id)
            masks = self._masks.get(agent_id, [])
        if why:
            raise CredentialError(why, code="storage_failed")
        return masks

    def shell_env(self, agent_id: str) -> dict[str, str]:
        """The variables an agent's own ``society_shell`` commands run with."""
        return self.values(agent_id)

    def redact(self, agent_id: str, text: str, *, cut: bool = False) -> str:
        """``text`` with every credential value of ``agent_id`` masked (may read the store).

        ``cut``: the text was shortened, so its end may hold the start of a value.
        """
        if not text:
            return text
        for _, pattern, env in self._masks_of(agent_id):
            text = pattern.sub(f"[credential {env}]", text)
        if cut and (start := self._open_end(agent_id, text)) >= _MIN_REDACT_CHARS:
            text = f"{text[:-start]}[credential]"
        return text

    def _open_end(self, agent_id: str, text: str) -> int:
        """How many characters at the end of ``text`` may be the start of a stored value."""
        longest = 0
        for value, _, _ in self._masks_of(agent_id):
            at = text.find(value[0], max(0, len(text) - len(value) + 1))
            while at >= 0 and not value.startswith(text[at:]):
                at = text.find(value[0], at + 1)
            if at >= 0 and len(value) >= _MIN_REDACT_CHARS:
                longest = max(longest, len(text) - at)
        return longest

    def redact_delta(self, agent_id: str, stream: str, message: str, piece: str) -> str:
        """What may be shown of ``stream`` after its next ``piece``.

        An end that may be the start of a value waits for the piece that tells; the
        finished block brings the whole text anyway.
        """
        before, held = self._held.pop(stream, ("", ""))
        text = self.redact(agent_id, held + piece if before == message else piece)
        if waiting := self._open_end(agent_id, text):
            self._held[stream] = (message, text[-waiting:])
            return text[:-waiting]
        return text

    def redact_payload(self, agent_id: str, payload: Any) -> Any:
        """``payload`` with every string in it redacted; unchanged objects are reused."""
        if not self._masks_of(agent_id):
            return payload
        if isinstance(payload, str):
            return self.redact(agent_id, payload)
        if isinstance(payload, dict):
            out: dict[Any, Any] = {}
            changed = False
            for key, item in payload.items():
                name = self.redact(agent_id, key) if isinstance(key, str) else key
                new = self.redact_payload(agent_id, item)
                changed = changed or new is not item or name != key
                out[name] = new
            return out if changed else payload
        if isinstance(payload, (list, tuple)):
            items = [self.redact_payload(agent_id, item) for item in payload]
            changed = any(a is not b for a, b in zip(items, payload, strict=True))
            return type(payload)(items) if changed else payload
        return payload


_VAULT: CredentialVault | None = None
_VAULT_ROOT: Path | None = None
_VAULT_LOCK = threading.Lock()


def vault_for(data_dir: Path) -> CredentialVault:
    """The process's vault for the society data folder ``data_dir``."""
    global _VAULT, _VAULT_ROOT
    root = Path(data_dir) / "credentials"
    with _VAULT_LOCK:
        if _VAULT is None or _VAULT_ROOT != root:
            _VAULT = CredentialVault(root)
            _VAULT_ROOT = root
        return _VAULT


def current_vault() -> CredentialVault | None:
    """The vault of the running society, or ``None`` before it started."""
    from .runtime import current_runtime

    rt = current_runtime()
    data_dir = getattr(rt, "data_dir", None) if rt is not None else None
    return vault_for(data_dir) if data_dir is not None else None
