"""Which risky actions ask the person, in which permission mode, and which never run.

One table for every surface (the assistant's browser, its tools, the shell),
so the rule a person reads in Settings is the rule the code applies.

Four severities, from the person's point of view:

``free``
    Runs in every mode: reading, searching, opening pages, filling forms.
``ask``
    A consequential step the person usually wants to see (send, publish,
    delete, book, cancel). Asks in Ask, Accept edits and Auto; runs under a
    standing "always allow" rule.
``confirm``
    Money and the person's identity: buying, paying, transferring money,
    typing payment details, deleting an account. Asks each time in every mode
    but Bypass; a standing "always allow" rule does not silence it.
``block``
    Never runs, whatever the mode or the person's rules: the dark web (Tor,
    I2P and the gateways that reach them from a normal browser). The agent
    is told why, so it explains instead of trying another way.

Bypass asks nothing (:func:`prompts_in_mode`): what would have asked runs and
is recorded with its reason. Only a ``block`` and the other refusals of
docs/risky-actions.md still stop a call there. Whom Bypass answers for is
``dodaios.safety.bypass``.

Pure functions, no IO.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from typing import Any, Final
from urllib.parse import unquote, urlsplit

from dodaios.core.mcp_names import OPEN_AGENTS_TOOL

from .command_impact import _normalize_word, commands_in, program_calls, without_redirects
from .command_limits import (
    changes_a_record,
    command_limits,
    holds_a_record,
    is_a_text,
    process_folder,
    publishes,
    seen_from,
    shows_nothing,
)

__all__ = [
    "PERMISSION_MODES",
    "RiskFinding",
    "Severity",
    "commit_category",
    "commit_severity",
    "host_risk",
    "input_risk",
    "payment_numbers",
    "plain_text",
    "prompts_in_mode",
    "shell_risk",
    "tool_call_risk",
]


class Severity(StrEnum):
    FREE = "free"
    ASK = "ask"
    CONFIRM = "confirm"
    BLOCK = "block"


#: The permission modes a conversation can be in, from strictest to loosest.
PERMISSION_MODES: Final[tuple[str, ...]] = ("always_ask", "ask", "accept_edits", "auto", "bypass")


@dataclass(frozen=True, slots=True)
class RiskFinding:
    """Why an action is risky: what the card or the refusal says."""

    severity: Severity
    category: str
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {"severity": str(self.severity), "category": self.category, "reason": self.reason}


def prompts_in_mode(severity: Severity, mode: str) -> bool:
    """Whether an action of this severity stops for the person in ``mode``.

    ``block`` never prompts: it is refused. Bypass never prompts. In the other modes ``ask``
    and ``confirm`` do, and ``free`` only in Always ask.
    """
    if severity is Severity.BLOCK or mode == "bypass":
        return False
    return severity is not Severity.FREE or mode == "always_ask"


# --- Sites -----------------------------------------------------------------

#: Overlay networks a normal browser reaches only through Tor or I2P.
_DARK_TLDS: Final[tuple[str, ...]] = (".onion", ".i2p", ".loki", ".bit")
#: Gateways that open .onion and .i2p sites from a normal browser ("tor2web",
#: "inproxy"). A name with a full onion or I2P key in front is one wherever it stands.
_DARK_GATEWAYS: Final[re.Pattern[str]] = re.compile(
    r"(^|\.)(onion\.(ws|ly|to|pet|re|cab|city|direct|sh|dog|link|moe|si|ink|foundation|"
    r"casa|top|in\.net|lu|pw|rip|guide|plus|nu|glass|sx)|tor2web\.[\w.]+|"
    r"torproject-gateway\.\w+|i2p\.(to|us|me|in|mooo\.com|tin0\.de)|"
    r"([a-z2-7]{16}|[a-z2-7]{56})\.onion\.[\w.-]+|[a-z2-7]{52}\.b32\.i2p\.[\w.-]+|"
    r"darknetlive\.com|dark\.fail)$",
    re.I,
)
_WEB_SCHEMES: Final[frozenset[str]] = frozenset({"", "http", "https", "ws", "wss", "ftp"})


def _host_of(url: str) -> str:
    """The host a browser opens for ``url``, in one spelling.

    Browsers drop control characters, read a backslash as a slash and any number
    of slashes as two, decode ``%6f`` and turn every kind of full stop into a dot.
    """
    text = "".join(c for c in str(url or "") if unicodedata.category(c) not in ("Cc", "Cf"))
    text = text.strip().replace("\\", "/")
    scheme, colon, rest = text.partition(":")
    if not colon or not re.fullmatch(r"[A-Za-z][A-Za-z0-9+-]*", scheme):
        scheme, rest = "", text  # ``market.onion:80/x`` has no scheme either
    if scheme.lower() == "view-source":
        return _host_of(rest)
    if scheme.lower() not in _WEB_SCHEMES:
        return ""
    host = re.split(r"[/?#]", rest.lstrip("/"), maxsplit=1)[0].rpartition("@")[2]
    host = unicodedata.normalize("NFKC", unquote(unquote(host))).replace("\u3002", ".")
    return re.sub(r":\d*$", "", host).lower().strip(". ")


def host_risk(url: str) -> RiskFinding | None:
    """A site the assistant never opens, or ``None`` for an ordinary site. A browser and
    a plain HTTP client find different hosts in ``http://a\\@b/``: neither may be one."""
    try:
        plain = (urlsplit(str(url or "").strip()).hostname or "").strip(".")
    except ValueError:  # no client opens it either
        plain = ""
    for host in (_host_of(url), plain):
        if not (host.endswith(_DARK_TLDS) or _DARK_GATEWAYS.search(host)):
            continue
        return RiskFinding(
            Severity.BLOCK,
            "dark_web",
            f"{host} is a dark-web address. Dodaios does not open Tor, I2P or their "
            "gateways: what is sold and shared there can make the person liable.",
        )
    return None


# --- Committing clicks -------------------------------------------------------

#: Kinds of committing click (``commit_gate._KINDS``) that move money.
_MONEY_KINDS: Final[frozenset[str]] = frozenset({"buy", "pay", "transfer"})
#: Kinds that end the person's account, hand a site their card or bank account,
#: or grant an app access to their account (an OAuth consent screen).
_ACCOUNT_KINDS: Final[frozenset[str]] = frozenset(
    {"close_account", "payment_details", "authorize"}
)


def commit_severity(kind: str) -> Severity:
    """How a committing click asks: money and accounts always, the rest by mode."""
    if kind in _MONEY_KINDS or kind in _ACCOUNT_KINDS:
        return Severity.CONFIRM
    return Severity.ASK


def commit_category(kind: str) -> str:
    """What the activity log calls a committing click: money as for every other tool."""
    return "money" if kind in _MONEY_KINDS else kind


# --- Typing into a field -------------------------------------------------------

#: A field for payment details, read from its autocomplete, name, id, placeholder
#: and label (``commit_target.describe_node``) as plain words (``_field_words``).
_PAYMENT_FIELD: Final[re.Pattern[str]] = re.compile(
    r"\bcc ?(num\w*|no|csc|cvc|cvv|exp\w*)\b|card ?num|\bcard ?(no|nr)\b|credit ?card|debit ?card|"
    r"\b(cvc|cvv|csc|cvn)\b|security ?code|expir\w*|\bexp ?(date|month|year)\b|"
    r"\biban\b|\bbic\b|\bswift ?(code|bic)\b|routing ?(number|no)\b|"
    r"account ?(number|no)\b|sort ?code|"
    r"kartennummer|kreditkarte|prüfnummer|ablaufdatum|kontonummer|"  # i18n-allow
    r"n[uú]mero (de |da |do )?(la |el )?(tarjeta|cart[aã]o|cuenta|conta)\b|"  # i18n-allow
    r"c[oó]digo de (seguridad|seguran[cç]a)|"  # i18n-allow
    r"fecha de (caducidad|vencimiento)|data de validade|"  # i18n-allow
    r"卡[号號]|信用卡|借[记記]卡|[银銀]行(?:卡|[账賬帳][号號户戶])|安全[码碼]|"  # i18n-allow
    r"有效期",  # i18n-allow
    re.I,
)
#: What a card number looks like when it is typed: 13 to 19 digits.
_CARD_DIGITS: Final[re.Pattern[str]] = re.compile(r"^(?:\d[ -]?){13,19}$")
#: How a card number stands inside a longer text: unbroken, or in the groups
#: printed on a card with the same separator between them. Any other row of
#: numbers is a table, a price list or an order number.
_CARD_SHAPES: Final[tuple[re.Pattern[str], ...]] = tuple(
    re.compile(rf"(?<!\d)(?={shape}(?!\d))")
    for shape in (
        r"(\d{14,19})",
        r"(\d{4}(?P<gap> ?[.\-_/|·•*] ?| )\d{4}(?P=gap)\d{4}(?P=gap)\d{4})",
        r"(\d{4}(?P<gap> ?[.\-_/|·•*] ?| )\d{6}(?P=gap)\d{4,5})",
    )
)
#: The first digits and lengths of the card networks.
_CARD_NETWORK: Final[re.Pattern[str]] = re.compile(
    r"3[0689]\d{12}|3[47]\d{13}|(?=(?:.{16}|.{19})$)(?:4|35|2[2-7])\d+|(?=.{16,19}$)[56]\d+"
)
_IBAN: Final[re.Pattern[str]] = re.compile(
    r"\b[A-Z]{2}\d{2}(?:[ .-]?[A-Z0-9]){11,30}\b", re.I
)


def plain_text(text: Any) -> str:
    """``text`` in one form: compatible characters, single blanks, nothing invisible."""
    shown = "".join(
        char for char in unicodedata.normalize("NFKC", str(text or ""))
        if unicodedata.category(char) != "Cf"
    )
    return " ".join(shown.split())


def _field_words(text: Any) -> str:
    """``card_cvc``, ``cardCvc`` and ``cvc2`` as separate words of letters."""
    return re.sub(r"[\W\d_]+", " ", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", plain_text(text)))


def _passes_luhn(digits: str) -> bool:
    total = 0
    for place, char in enumerate(reversed(digits)):
        value = int(char) * (1 + place % 2)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def _is_iban(text: str) -> bool:
    compact = re.sub(r"[ .-]", "", text).upper()
    digits = "".join(str(int(char, 36)) for char in compact[4:] + compact[:4])
    # Words that follow a "WS24" are no account number: that one is mostly digits.
    return len(re.findall(r"\d", compact)) > 9 and int(digits) % 97 == 1


def _lines(text: Any) -> str:
    """The plain form of ``text`` with its lines and table cells kept apart."""
    return "\n".join(plain_text(cell) for cell in re.split(r"[\t\n\r\v\f]+", str(text or "")))


def payment_numbers(text: Any) -> list[str]:
    """Every card number and IBAN inside ``text``, as they stand in its plain form.

    A card number here has 14 digits or more: a mobile number with its country
    code has 13 and is typed into every contact form.
    """
    lines = _lines(text)
    found = []
    for match in _IBAN.finditer(lines):
        # The words after the number look like more of it.
        ends = [end.start() for end in re.finditer(r"[ .-]|$", match.group())]
        found += [match.group()[:end] for end in ends if _is_iban(match.group()[:end])][-1:]
    for shape in _CARD_SHAPES:
        for match in shape.finditer(lines):
            digits = re.sub(r"\D", "", match.group(1))
            if _CARD_NETWORK.fullmatch(digits) and _passes_luhn(digits):
                found.append(match.group(1))
    return found


def input_risk(target: Any, text: str = "") -> RiskFinding | None:
    """Typing payment details into a page is ``confirm``; any other field is page work."""
    field = ""
    if isinstance(target, dict):
        field = " ".join(str(target.get(k) or "") for k in ("field", "label", "type"))
    if (
        _PAYMENT_FIELD.search(_field_words(field))
        or _CARD_DIGITS.match(_lines(text).strip())
        or payment_numbers(text)
    ):
        return RiskFinding(
            Severity.CONFIRM,
            "payment_details",
            "Typing payment details (card or bank account) into the page.",
        )
    return None


# --- Shell ---------------------------------------------------------------

_DARK_REASON: Final[str] = "Starts Tor or I2P or reaches a dark-web address."
_SHELL_RULES: Final[tuple[tuple[Severity, str, re.Pattern[str], str], ...]] = (
    (
        Severity.BLOCK,
        "dark_web",
        re.compile(r"\btor(\.exe)?\s|\btorsocks\b|\bproxychains\b.*\.onion|\.onion\b|\bi2pd?\b",
                   re.I),
        _DARK_REASON,
    ),
    (
        Severity.CONFIRM,
        "disk_wipe",
        re.compile(
            # Bounded: without that a long line of options takes minutes.
            r"\brm\s+(?:(?:-[a-z]+|--(?:recursive|force|no-preserve-root))\s+){0,4}"
            r"(?:-[a-z]*r[a-z]*|--recursive)\b(?:\s+(?:-[a-z]+|--[a-z-]+|--)){0,4}\s+"
            r"(/|~/?\*?|\$\{?HOME\}?/?\*?|/\*|c:\\?)(\s|$)|"
            r"\bformat(\.com)?\s+[a-z]:|\bmkfs(\.\w+)?\b|\bdd\s+.*\bof=/dev/|"
            r"\bdiskpart\b|Remove-Item\s+.{0,200}-Recurse.{0,200}\s(c:\\?|\$env:USERPROFILE)\s*$|"
            r"\bcipher\s+/w\b",
            re.I,
        ),
        "Erases a whole disk, the home folder or the system drive.",
    ),
    (
        Severity.CONFIRM,
        "credentials",
        re.compile(
            r"\bcmdkey\s+/list\b|\bsecurity\s+(?:find-(?:generic|internet)-password|dump-keychain)\b|"
            r"Login\\?\sData|/(?:Default|Profile \d+)/Lo[^\s/'\"]*[*?]|"
            r"\blogins\.json\b|\bkey[34]\.db\b|\\Credentials\\|\.ssh/['\"]?id_\w+(?!\.pub)|"
            r"\.aws/credentials\b|\.netrc\b|\bmimikatz\b",
            re.I,
        ),
        "Reads stored passwords, browser logins or private keys.",
    ),
    (
        Severity.CONFIRM,
        "money",
        re.compile(r"\bstripe\s+(charges|payment_intents|payouts|transfers|refunds)\s+create\b",
                   re.I),
        "Moves real money through a payment provider.",
    ),
    (
        Severity.ASK,
        "remote_code",
        re.compile(r"\b(curl|wget|iwr|Invoke-WebRequest)\b[^|]*\|\s*(ba|z)?sh\b|"
                   r"\biex\s*\(|Invoke-Expression", re.I),
        "Downloads code from the internet and runs it at once.",
    ),
    (
        Severity.ASK,
        "history_rewrite",
        re.compile(r"\bgit\s+push\b[^\n;|&]*\s(--force|-f)\b|\bgit\s+reset\s+--hard\b|"
                   r"\bgit\s+clean\s+-[a-z]*f", re.I),
        "Rewrites or throws away git history or uncommitted work.",
    ),
)


_RULES: Final[dict[str, re.Pattern[str]]] = {rule[1]: rule[2] for rule in _SHELL_RULES}
_ORDER: Final[tuple[Severity, ...]] = tuple(Severity)

#: Tor and I2P as a program, a service or an app.
_DARK_NAME: Final[re.Pattern[str]] = re.compile(
    r"(?:tor|torify|torsocks|i2p|i2pd|i2prouter|i2psvc|start-tor-browser)(?:@\w+)?"
    r"(?:\.(?:service|exe|app|desktop|lnk))?|tor[ _-]?browser[\w .-]*"
    r"|homebrew\.mxcl\.(?:tor|i2pd?)(?:\.plist)?|org\.torproject\.[\w.-]+"
)
#: Programs that start a service or an app when they are told to, and the words for it.
_MANAGERS: Final[frozenset[str]] = frozenset(
    "systemctl service rc-service brew launchctl sc net snap flatpak".split()
)
_STARTS: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:.*re)?start|enable|reenable|run|load|bootstrap|kickstart"
)
#: Programs that start or open what they are given.
_OPENERS: Final[frozenset[str]] = frozenset(
    "start start-process start-service open xdg-open gtk-launch".split()
)
#: Programs that take an address without ``https://``.
_FETCHERS: Final[frozenset[str]] = frozenset(
    "curl wget http https xh aria2c iwr irm invoke-webrequest invoke-restmethod ssh nc ncat "
    "telnet lynx w3m links open start xdg-open".split()
)


def _is_dark_program(path: str) -> bool:
    """``tor``, ``C:\\Tor\\tor.exe``, or anything in the folder of the Tor Browser."""
    parts = path.lower().replace("\\", "/").rstrip("/").split("/")
    return _DARK_NAME.fullmatch(parts[-1]) is not None or any(
        re.fullmatch(r"tor[ _-]?browser(?:\.app)?", part) for part in parts
    )


def _is_dark_app(target: str, *, by_name: bool) -> bool:
    """The same for what is opened: ``~/Pictures/Tor`` is a folder and ``tor-browser.pdf`` a
    document. A web address is :func:`host_risk`'s alone."""
    path = target.replace("\\", "/").rstrip("/")
    program = re.search(
        r"(?i)\.(?:exe|app|desktop|lnk)$|(?:^|/)(?:s?bin/[^/]+|start-tor-browser)$", path
    )
    if program is None and (not by_name or re.search(r"/|\.[a-zA-Z][a-zA-Z0-9]{1,4}$", path)):
        return False
    return "://" not in target and _is_dark_program(target)


def _reaches_the_dark_web(words: Sequence[str]) -> bool:
    name, args = _normalize_word(words[0]), words[1:]
    if _is_dark_program(words[0]):
        return True
    by_name = name not in ("open", "xdg-open") or "-a" in args
    if name in _OPENERS and any(_is_dark_app(a, by_name=by_name) for a in args):
        return True
    if name in _MANAGERS and any(map(_STARTS.fullmatch, args)) and any(map(_is_dark_program, args)):
        return True
    addresses = [part for a in args for part in (a, a.partition("=")[2])]
    return any(
        host_risk(a) is not None for a in addresses if "://" in a or name in _FETCHERS
    )


#: What ``command_limits`` finds in a line and no rule covers, next to the rules above.
_FINDINGS: Final[dict[str, str]] = {
    "disk_access": "Gives a whole disk or partition to a program that may write to it.",
    "safety_records": "Can change the app's own safety records (the audit log, the standing "
    "rules, a stop, its settings file) or the settings a coding agent takes its access mode from.",
    "app_control": "Uses the person's control key to delete, start or end something in the app, "
    "or calls the app without saying who calls.",
    "unreadable": "Nested so deeply that nobody can say what it runs.",
}
#: What asks until a rule covers it, next to the rules above (``command_limits.publishes``).
_STEPS: Final[dict[str, str]] = {
    "publish": "Sends or publishes something beyond this computer: a push, a merge, a package, "
    "a public address.",
}
#: The same for what never runs.
_REFUSALS: Final[dict[str, str]] = {
    "persons_alone": "Only the person can do this, in the app or in their own terminal.",
}


def shell_risk(command: str, folder: str = "", *, as_typed: bool = True) -> RiskFinding | None:
    """The most severe rule a shell command matches, or ``None``.

    Every rule is held against the text as written and against each program call
    in the words the program gets (``command_impact.program_calls``), from the
    program on: ``grep "rm -rf /" notes`` deletes nothing. What the calls do to a disk,
    a home folder, a private key or the app comes from ``command_limits``. ``folder`` is
    where the command starts. A program that starts without a shell gets words only
    (``as_typed`` is false): a text among them is none it could run.
    """
    text = str(command or "")
    return _rated(text, command_limits(text, folder), as_typed)


@lru_cache(maxsize=32)
def _rated(text: str, limits: frozenset[str], as_typed: bool) -> RiskFinding | None:
    """:func:`shell_risk`, remembered: one call is judged by the tier, by whoever may answer
    it and by the card."""
    # ``permanent_delete``, and a stored key that is no private one, ask by mode only.
    found = limits & {"disk_wipe", *_FINDINGS, *_REFUSALS}
    found |= {"credentials"} if "private_keys" in limits else set()
    for words in program_calls(text):
        name = _normalize_word(words[0])
        plain = " ".join([name, *words[1:]])
        found |= {rule[1] for rule in _SHELL_RULES if rule[2].match(plain)}
        if _reaches_the_dark_web(words):
            found |= {"dark_web"}
        if publishes(name, without_redirects(words)[1:]) and not words.misread:
            found |= {"publish"}
        if not shows_nothing(name) and _RULES["credentials"].search(
            " ".join(w for w in words if not is_a_text(w))
        ):
            found |= {"credentials"}
    findings = [
        RiskFinding(severity, category, reason)
        for severity, category, pattern, reason in _SHELL_RULES
        if category in found or as_typed and pattern.search(text)
    ]
    findings += [
        RiskFinding(severity, category, reason)
        for severity, said in (
            (Severity.CONFIRM, _FINDINGS), (Severity.ASK, _STEPS), (Severity.BLOCK, _REFUSALS)
        )
        for category, reason in said.items()
        if category in found
    ]
    return _worst(findings)


def _worst(findings: Iterable[RiskFinding | None]) -> RiskFinding | None:
    return max(
        (found for found in findings if found is not None),
        key=lambda found: _ORDER.index(found.severity),
        default=None,
    )


# --- Any tool call -------------------------------------------------------------

#: The file tools of the app's own runner and of Claude Code.
_FILE_EDITORS: Final[frozenset[str]] = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
#: Arguments that hold an address, and those that hold what somebody writes.
_URL_KEYS: Final[frozenset[str]] = frozenset({"url", "start_url", "href"})


def _addresses(args: Any, key: str = "") -> list[str]:
    """Every web address the call is given, at any depth and under any name; a
    message that is nothing but a link is still a message."""
    from dodaios.trust.hard_limits import BODY_KEYS

    if isinstance(args, dict):
        return [url for k, value in args.items() for url in _addresses(value, str(k))]
    if isinstance(args, (list, tuple)):
        return [url for value in args for url in _addresses(value, key)]
    text = args.strip() if isinstance(args, str) else ""
    is_link = re.match(r"(?i)https?:\S+$", text) is not None and key not in BODY_KEYS
    return [text] if key in _URL_KEYS or is_link else []


def _started(args: Any, folder: str, *, later: bool = False) -> list[tuple[str, str]]:
    """Every command line of a call and the folder it starts in, ``""`` if nobody knows.

    One below the call's own arguments is saved for ``later``: a workflow step, which
    starts in the app's folder unless it names another.
    """
    if isinstance(args, (list, tuple)):
        return [found for item in args for found in _started(item, folder, later=later)]
    if not isinstance(args, dict):
        return []
    folder = seen_from(folder or (process_folder() if later else ""), str(args.get("cwd") or ""))
    own = {key: value for key, value in args.items() if key in ("command", "cmd")}
    return [(line, folder) for line in commands_in(own)] + [
        found for key, value in args.items() if key not in own
        for found in _started(value, "", later=True)
    ]


#: The tools that open a coding agent, with the actions that do. In its own folder that one may
#: write unasked.
_AGENT_OPENERS: Final[dict[str, tuple[str, ...]]] = {
    "coding-session": ("open",),
    "workspace-orchestrate": ("create", "open_workspace"),
    "team_thread": ("start",),
    "delegate": ("",),
}


def _opened_at_a_record(tool_name: str, args: dict[str, Any]) -> bool:
    """Whether a call names such a folder for a coding agent: that holds such a file, or lies
    above the settings of one (the home folder). Where it takes the folder of a project or of
    what is open it is not looked at: that is where the person works."""
    calls: Any = ()
    if tool_name.endswith(OPEN_AGENTS_TOOL):  # each coding CLI puts the server's name in front
        calls = args.get("agents")
    elif str(args.get("action") or "") in _AGENT_OPENERS.get(tool_name, ()):
        calls = [args, args.get("options")]
    given = [one for one in calls if isinstance(one, dict)] if isinstance(calls, list) else []
    named = [str(one.get(key) or "") for one in given for key in ("folder", "cwd")]
    # As the tools read it: without blanks and quotes around it, from the app's own folder.
    return any(
        holds_a_record(seen_from(process_folder(), place))
        for name in named if (place := name.strip().strip('"'))
    )


def _edited(tool_name: str, args: dict[str, Any], folder: str) -> list[str]:
    """The files a call changes: that of a file tool, those of an action of the app."""
    if tool_name in _FILE_EDITORS:
        path = args.get("file_path") or args.get("path") or args.get("notebook_path") or "."
        return [seen_from(folder, str(path))]
    from dodaios.app_actions.catalog import written_files

    return [
        file for method, path, sent in _app_action(tool_name, args)
        for file in written_files(method, path, sent, str(sent.get("workspace_id") or ""))
    ]


def _app_action(tool_name: str, args: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    """The action of the app a call runs: its method, its path and the fields it sets."""
    if tool_name != "run-app-action":
        return []
    from dodaios.app_actions.catalog import call_params, live_catalog

    entry, params = live_catalog().get(str(args.get("action_id") or "")), args.get("params")
    if entry is None or not isinstance(params, dict):
        return []
    params = call_params(args, judged=True)
    body = params.get("body")
    return [(entry.method, entry.path, {**(body if isinstance(body, dict) else {}), **params})]


def tool_call_risk(
    tool_name: str, args: dict[str, Any] | None, folder: str = ""
) -> RiskFinding | None:
    """What this table says about one tool call: ``ask``, ``confirm``, ``block`` or ``None``.

    A call that moves money (``trust.hard_limits`` "money") is ``confirm``; a
    shell command is read by :func:`shell_risk`, also one that is saved for
    later (a workflow step) or that a connected tool takes under another name
    (``argv``, ``script``); an address on the dark web is blocked. Anything
    else is left to the tool's own tier and the mode. ``folder`` is where the tool's
    commands start (``risk_tier.folder_of``).
    """
    from dodaios.app_actions.catalog import debugged_line
    from dodaios.trust.hard_limits import command_lines, hard_limit_for

    args = args if isinstance(args, dict) else {}
    findings = [host_risk(url) for url in _addresses(args)]
    lines = _started(args, folder)
    said = command_lines(tool_name, args)
    if set(said.splitlines()) - {part for line, _ in lines for part in line.splitlines()}:
        lines.append((said, seen_from(folder, str(args.get("cwd") or ""))))
    findings += [shell_risk(line, start) for line, start in lines]
    findings += [
        shell_risk(*debugged_line(*action), as_typed=False)
        for action in _app_action(tool_name, args)
    ]
    if _reaches_the_dark_web(["start", str(args.get("app_name") or "")]):
        findings.append(RiskFinding(Severity.BLOCK, "dark_web", _DARK_REASON))
    try:
        limit = hard_limit_for(tool_name, args, recipients_known=lambda _: True)
    except Exception:  # noqa: BLE001 — a broken check must not invent a card
        limit = None
    if limit == "money":
        findings.append(
            RiskFinding(
                Severity.CONFIRM, "money", "Moves real money: paying, buying or transferring."
            )
        )
    if _opened_at_a_record(tool_name, args) or any(
        map(changes_a_record, _edited(tool_name, args, folder))
    ):
        findings.append(
            RiskFinding(Severity.CONFIRM, "safety_records", _FINDINGS["safety_records"])
        )
    return _worst(findings)
