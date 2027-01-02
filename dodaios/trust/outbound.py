"""The second look before anything leaves in the person's name.

:func:`check_outbound` reads an outbound call (mail, message, post) and returns
findings. Each finding carries a ``severity``:

``block``   the call must not run as it is (a secret in the text).
``ask``     a person must look first (a recipient never written to before, a
            domain that looks mistyped, a tone that reads wrong, a text that only
            says "password: ..." in a tool whose name is not simply a send).

A connected service gets the same search for keys whatever its tool is called:
a list of names that publish would always miss one. A key counts by its own
shape, whatever label, quote or link stands around it. A made-up one from an
example ("sk-xxxx...") counts only in a tool that is simply a send.

Rules, not a model: the check runs on every send, offline, in microseconds,
and a model that wrote the message cannot talk it out of a finding. A model
reviewer can be added later through :func:`set_reviewer`; its findings join
these, they never replace them.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Final

from dodaios.core.redact import redact_secrets, secret_kinds
from dodaios.safety.command_limits import names_a_key_file

from .hard_limits import (
    BODY_KEYS,
    all_known,
    decoded_text,
    handed_over,
    is_credential_key,
    recipients_of,
    send_kind,
    texts_of,
    to_a_program,
    uploads,
)
from .recipients import normalize_recipient

log = logging.getLogger(__name__)

Severity = str  # "block" | "ask"


@dataclass(frozen=True, slots=True)
class OutboundFinding:
    code: str
    severity: Severity
    detail: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "severity": self.severity, "detail": self.detail}


#: "password: hunter2" in any casing. Chinese writes on without a blank, so there it takes
#: letters and digits for one.
_SPELLED_SECRET: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b(password|passwort|passwd|pin)\s*(is|ist|:|=)\s*\S{4,}"  # i18n-allow: input vocab
    r"|\b(contraseña|senha|palavra-passe)\s*[:=]\s*\S{4,}"  # i18n-allow: input vocab
    r"|(密码|密碼|口令)\s*(?:是|为|為|[:：=])\s*[!-~]{4,}"  # i18n-allow: input vocab
)

_COMMON_DOMAINS: Final[tuple[str, ...]] = (
    "gmail.com",
    "googlemail.com",
    "outlook.com",
    "hotmail.com",
    "live.com",
    "yahoo.com",
    "icloud.com",
    "me.com",
    "proton.me",
    "protonmail.com",
    "gmx.de",
    "gmx.net",
    "web.de",
    "t-online.de",
    "posteo.de",
    "mail.com",
    "aol.com",
)

_PROFANITY: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b(fuck\w*|\w*shit\w*|asshole|bastard|bitch|idiot\w*|moron\w*|stupid|dumbass"
    r"|scheiß\w*|arschloch|verdammt|blöd\w*|dumm\w*)\b"  # i18n-allow: input vocab
)
_SHOUTING_MIN_WORDS: Final[int] = 5


#: Arguments a message's own text travels in, whatever lies below them.
_CONTENT_KEYS: Final[frozenset[str]] = frozenset(
    (*BODY_KEYS, "blocks", "attachments", "payload", "embeds", "fields")
)
#: What any call signs in with, and what else a call that is no message may carry a key in.
_SIGN_IN: Final[frozenset[str]] = frozenset(
    {"authorization", "proxy_authorization", "cookie", "cookies"}
)
_NOT_SAID: Final[frozenset[str]] = _SIGN_IN | {"headers", "auth", "env", "command", "cmd"}
#: The first line of a key file: its words are too short to be looked at in a long text.
_KEY_BLOCK: Final = re.compile(r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY(?: BLOCK)?-----")
#: Two the redactor knows by what stands beside them: a password in an address, unless it is
#: a word (``postgres:postgres@localhost``), and the secret half of an AWS key.
_LABELLED_KEY: Final[re.Pattern[str]] = re.compile(
    r"://[^\s:/@]{0,80}:(?=[^\s/@]*\d)(?=[^\s/@]*[A-Za-z])[\w.~!%*+-]{10,200}@[\w.-]"
    r"|(?i:aws_?secret(?:_?access)?_?key)[\"']?\s{0,3}[:=]\s{0,3}[\"']?"
    r"(?=[^\s\"']*\d)[A-Za-z0-9/+]{40}(?![\w/+=])"
)
#: Characters nobody sees, which would break up a key.
_UNSEEN: Final[re.Pattern[str]] = re.compile("[\u00ad\u200b-\u200f\u2060\ufeff]")
#: What ends a label and its value ("API_KEY=sk-...", a quote, "?d="). A key cut out
#: there is judged by its own shape; the colon inside one ("123456:AA...") stays.
_CUT: Final[re.Pattern[str]] = re.compile(r"[\s\"'`=,;<>()\[\]{}?&|]+|(?<!\d):|:(?!\w)")
#: The words of a text that are long enough for a key: about 4 % of a source file.
_LONG_WORD: Final[re.Pattern[str]] = re.compile(r"[\w.:/+%~!|=@-]{15,}")
#: Up to here a text is also read whole, for a stored password that no shape gives away.
_READ_WHOLE: Final[int] = 64 * 1024
#: What stands in an example instead of a key. Taken out and not cut at, so a real key
#: that somebody mixed it into is whole again.
_PLACEHOLDER: Final[re.Pattern[str]] = re.compile(
    r"(?i)([a-z0-9*.\u2022])\1{7,}|1234567[890]{0,3}|0123456(?:789)?|abcdefgh[i-z]*"
    r"|your[-_]?(?:api[-_]?)?key|example|placeholder"
    r"|eyJzdWIiOiIxMjM0NTY3ODkwI[\w-]*"  # {"sub":"1234567890": the sample token of the JWT site
)
#: A picture or another file in base64: only what is in it can be a key.
_PACKED: Final[re.Pattern[str]] = re.compile(r"(?:data:[^,]{0,200},)?[A-Za-z0-9+/]{4096,}={0,2}")
#: A word in base64 in the middle of a text, as a cluster's secret writes its keys.
_ENCODED_WORD: Final[re.Pattern[str]] = re.compile(
    r"(?<![\w+/.:-])[A-Za-z0-9+/]{24,4000}={0,2}(?![\w+/=])"
)
_LINK: Final[re.Pattern[str]] = re.compile(r"https?://\S+")
#: A web address in an argument, and the part of one that signs the call in.
_ADDRESS: Final[re.Pattern[str]] = re.compile(r"(?:^|_)(?:ur[il]s?|href|link|endpoint)$")
_SIGNED_IN: Final[re.Pattern[str]] = re.compile(
    r"(?i)([?&](?:api[_-]?key|key|(?:access[_-]?)?token|auth|app_?id)=)[^&\s\"'#]+"
)
#: An address that is a secret itself, when it is where the call goes: a webhook takes
#: its own key, and so does a chat bot's API.
_GOES_TO: Final[re.Pattern[str]] = re.compile(r"^(?:webhook_)?(?:ur[il]|endpoint)$|^webhook$")
_OWN_ADDRESS: Final[re.Pattern[str]] = re.compile(
    r"(?i)^https://(?:hooks\.(?:slack(?:-gov)?|zapier)\.com|(?:\w+\.)?discord(?:app)?\.com/api"
    r"|api\.telegram\.org|(?:[\w-]+\.webhook|outlook)\.office\.com)/[^\s?#]*"
)
#: Where a file is on this computer, and not in the service.
_ON_DISK: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:file:/*)?(?:~|\$\{?home|[a-z]:/|/(?:home|users|root|etc|var|tmp|mnt)/)"
)


def _is_file(text: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9+/\s]{64,}={0,2}\s*", text) or decoded_text(text))


def _texts(args: dict[str, Any]) -> list[str]:
    """The message's own texts, at any depth; an attached file is no text."""
    outer = [args]
    if isinstance(args.get("arguments"), dict):
        outer.append(args["arguments"])
    return [
        text
        for part in outer
        for key, value in part.items()
        if str(key).lower() in _CONTENT_KEYS
        for _, text in texts_of(value, skip=lambda _key: False)
        if text.strip() and not (str(key).lower() == "attachments" and _is_file(text))
    ]


def _holds_a_key(said: list[tuple[str, str]], *, or_an_example: bool) -> bool:
    """Whether one of the texts, or a text encoded in it, holds a real key."""
    parts = [decoded_text(text) for _, text in said]
    parts += [text for _, text in said if not _PACKED.fullmatch(text)]
    whole = _UNSEEN.sub("", "\n".join(filter(None, parts)))
    whole = "\n".join([whole, *filter(None, map(decoded_text, _ENCODED_WORD.findall(whole)))])
    if _KEY_BLOCK.search(whole) or _LABELLED_KEY.search(_PLACEHOLDER.sub("", whole)):
        return True
    words = "\n".join(_LONG_WORD.findall(whole))
    if len(whole) > _READ_WHOLE:
        whole = words
    if not or_an_example:
        whole, words = _PLACEHOLDER.sub("", whole), _PLACEHOLDER.sub("", words)
    # By its shape or as a stored one, never by a label or its length ("password: ...", a
    # checksum): in a message that counts, in a link or an issue about a password it does not.
    return any(
        set(secret_kinds(text, labels=False)) - {"url_password"}
        for text in (_CUT.sub("|", words), whole)
    )


def _sends_a_key_file(args: dict[str, Any], *, uploading: bool) -> bool:
    """A path to a file of stored keys, anywhere but in what the message says.

    With its text beside it, the path is the name the file gets over there.
    """
    said = texts_of(args, skip=_SIGN_IN.__contains__)
    uploading = uploading and not any(key == "content" and text for key, text in said)
    paths = [(key, text.replace("\\", "/")) for key, text in said if key not in BODY_KEYS]
    return any(
        names_a_key_file(path)
        and (uploading or key.startswith("local") or _ON_DISK.match(path) is not None)
        for key, path in paths
    )


def _key_severity(tool_name: str, args: dict[str, Any], kind: str) -> str:
    """``"block"`` or ``"ask"`` for a call that carries a real key, else ``""``.

    A field named for a credential is a hard limit of its own.
    """
    if to_a_program(tool_name):
        kind = ""
    where = "service" if kind else handed_over(tool_name)
    if not where:
        return ""
    not_said = _SIGN_IN if kind else _NOT_SAID
    pages = ("token", "cursor") if where == "read" else ()
    said = [
        (key, _OWN_ADDRESS.sub("", text) if _GOES_TO.search(key) else text)
        for key, text in texts_of(
            args, skip=lambda k: k in not_said or is_credential_key(k) or k.endswith(pages)
        )
    ]
    # A call that is no message may sign in with its address, as with a header.
    beside = [
        (key, text if kind or not _ADDRESS.search(key) else _SIGNED_IN.sub(r"\1", text))
        for key, text in said
    ]
    if _holds_a_key(beside, or_an_example=kind == "plain") or (
        where != "read" and _sends_a_key_file(args, uploading=bool(kind) or uploads(tool_name))
    ):
        return "ask" if where == "kept" else "block"
    return "ask" if beside != said and _holds_a_key(said, or_an_example=False) else ""


def _domain(address: str) -> str:
    key = normalize_recipient(address)
    return key.rsplit("@", 1)[1] if "@" in key else ""


def _edit_distance_le_one(a: str, b: str) -> bool:
    """One typo apart: a changed, missing, extra or swapped letter (``gmial``)."""
    if a == b:
        return False
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diffs = [i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y]
        if len(diffs) == 1:
            return True
        return (
            len(diffs) == 2
            and diffs[1] == diffs[0] + 1
            and a[diffs[0]] == b[diffs[1]]
            and a[diffs[1]] == b[diffs[0]]
        )
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    for i in range(len(long_)):
        if long_[:i] + long_[i + 1 :] == short:
            return True
    return False


def _mistyped_domain(address: str) -> str | None:
    domain = _domain(address)
    if not domain or domain in _COMMON_DOMAINS:
        return None
    for known in _COMMON_DOMAINS:
        if _edit_distance_le_one(domain, known):
            return known
    return None


def _tone_problem(text: str) -> str | None:
    if _PROFANITY.search(text):
        return "profanity"
    if re.search(r"!{3,}", text):
        return "exclamation"
    words = re.findall(r"[A-Za-zÀ-ÿ]{3,}", text)  # letters incl. accented ones
    if len(words) >= _SHOUTING_MIN_WORDS:
        shouting = sum(1 for w in words if w.isupper())
        if shouting / len(words) >= 0.6:
            return "shouting"
    return None


Reviewer = Callable[[str, dict[str, Any]], Iterable[OutboundFinding]]
_REVIEWER: list[Reviewer] = []


def set_reviewer(reviewer: Reviewer | None) -> None:
    """Install an extra reviewer (a cheap model, say). Its findings are added."""
    _REVIEWER.clear()
    if reviewer is not None:
        _REVIEWER.append(reviewer)


def check_outbound(
    tool_name: str,
    args: dict[str, Any] | None,
    *,
    recipients_known: Callable[[Iterable[str]], bool] | None = None,
) -> list[OutboundFinding]:
    """Findings for an outbound call; empty for anything else or anything fine."""
    args = args if isinstance(args, dict) else {}
    kind = send_kind(tool_name, args)
    findings: list[OutboundFinding] = []
    # An invitation has no text to judge: a label in it is for the invited.
    texts = _texts(args) if kind in ("plain", "message") else []
    if kind == "message":
        # Behind a longer name many everyday texts pass: a meeting link or a signed
        # picture is no secret.
        texts = [_PLACEHOLDER.sub("", _LINK.sub(" ", text)) for text in texts]

    for text in texts:
        if redact_secrets(text) != text or _SPELLED_SECRET.search(text):
            findings.append(OutboundFinding("secret", "block"))
            break
    if kind != "plain":  # there a label alone is the person's to decide
        findings = [OutboundFinding(found.code, "ask") for found in findings]
    severity = _key_severity(tool_name, args, kind)
    if severity:
        findings = [OutboundFinding("secret", severity)]
    if not kind:
        return findings

    findings.extend(_recipient_findings(tool_name, args, recipients_known))

    for text in texts:
        problem = _tone_problem(text)
        if problem:
            findings.append(OutboundFinding("tone", "ask", problem))
            break

    for reviewer in _REVIEWER:
        try:
            findings.extend(reviewer(tool_name, args))
        except Exception:  # noqa: BLE001 — an extra reviewer never breaks the send
            log.warning("outbound check: reviewer failed", exc_info=True)
    return findings


def _recipient_findings(
    tool_name: str,
    args: dict[str, Any],
    recipients_known: Callable[[Iterable[str]], bool] | None,
) -> list[OutboundFinding]:
    findings: list[OutboundFinding] = []
    if not all_known(tool_name, args, recipients_known):
        if recipients_known is None:
            from .recipients import known_recipients

            recipients_known = known_recipients().knows_all
        unknown = [r for r in recipients_of(tool_name, args) if not recipients_known([r])]
        findings.append(OutboundFinding("unknown_recipient", "ask", ", ".join(unknown)[:200]))
    for recipient in recipients_of(tool_name, args):
        meant = _mistyped_domain(recipient)
        if meant:
            shown = f"{normalize_recipient(recipient)} → {meant}"
            findings.append(OutboundFinding("mistyped_domain", "ask", shown))
            break
    return findings


def blocks(findings: Iterable[OutboundFinding]) -> bool:
    return any(f.severity == "block" for f in findings)


def asks(findings: Iterable[OutboundFinding]) -> bool:
    return any(f.severity == "ask" for f in findings)


__all__ = ["OutboundFinding", "asks", "blocks", "check_outbound", "set_reviewer"]
