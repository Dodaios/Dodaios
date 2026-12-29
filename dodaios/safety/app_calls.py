"""Shell lines that reach the app itself without saying who calls.

Every program the assistant or another agent starts carries a mark, and under it the app's
own command line refuses what the app keeps for the person (``cli_ctl.client``). A line gets
past that when it takes the mark off, starts the command line somewhere the mark does not
reach, or talks to the app's local address itself. Such a line asks (``app_control``), but not
in Bypass, where nothing asks. What is the person's alone behind it is refused in every mode
(``persons_alone``).

Only the line is read. What it does not say (a script, an address from a file), the app sees
when the request comes in, as long as the program still runs below a marked one
(``core/calling_program.py``). A dev server on another port is not the app.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from itertools import islice
from typing import Final
from urllib.parse import unquote, urlsplit

from .command_impact import _INTERPRETERS, _normalize_word, _tokens, program_calls
from .program_rules import app_command, asks_first, is_the_persons
from .shell_words import ENTER, LEAVE

HTTP_PROGRAMS: Final[frozenset[str]] = frozenset(
    "curl curlie wget http https httpx xh iwr irm invoke-webrequest invoke-restmethod".split()
)
_SOCKETS: Final[frozenset[str]] = frozenset("nc ncat netcat socat telnet websocat wscat".split())
#: Programs that show, look for or write a text and change no variable with it.
_ONLY_TEXT: Final[frozenset[str]] = frozenset(
    "echo printf printenv cat tee head tail less grep egrep fgrep rg ag sed awk sort uniq wc "
    "diff git gh test [ [[".split()
)
#: Programs that start another one outside this shell's environment.
_ELSEWHERE: Final[frozenset[str]] = frozenset(
    "sudo doas su runuser pkexec systemd-run at batch crontab tmux screen launchctl "
    "schtasks".split()
)
#: ``ssh`` to this computer does as well; another one has an app of its own.
_THIS_COMPUTER: Final[re.Pattern[str]] = re.compile(r"(?i)(?:.*@)?(?:localhost|127\.[\d.]+|::1)")
#: The app's command line, by any of its names, and how many programs in one call are read.
_NAMES_IT: Final[re.Pattern[str]] = re.compile(r"(?i)\b(?:dodaios|jarvis|jctl)")
_MAX_NAMED: Final[int] = 20
#: The mark, also that of work from outside, and where a line sets or drops the agent's chat; a
#: program may read that one.
_MARK: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?<![A-Z\d_])(?:jarvis|dodaios)_(?:CLI_CALLER|WORK_FROM_OUTSIDE)\b"
    r"|(?<![A-Z\d_$])(?<!\$\{)(?:jarvis|dodaios)_CHAT_SESSION\b"
)
#: Programs that take every variable from what runs behind them, or one the line does not name.
_CLEARS: Final[dict[str, re.Pattern[str]]] = {
    "env": re.compile(r"-[a-zA-Z]*i[a-zA-Z]*|-|--ignore-environment|(?:-u|--unset=)?\$.*"),
    "exec": re.compile(r"-[a-z]*c[a-z]*"),
    "setpriv": re.compile(r"--reset-env"),
    "unset": re.compile(r"\$.*"),
}
#: The control key, as a line may name it, the variable that says where the app is, and what
#: code gets the key with.
_APP_NAMED: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?<![A-Z\d_])(?:(?:jarvis|dodaios)(?:CTL)?_CONTROL_(?:API_)?KEY|JARVIS_KEY"
    r"|(?:jarvis|dodaios)CTL_BASE_URL|jctl_[\w-]{8,})"
)
_APP_IN_CODE: Final[re.Pattern[str]] = re.compile(
    r"(?<!\w)(?:get_control_key|JarvisClient|cli_ctl\.config)"
)
_DEFAULT_PORT: Final[int] = 47821
#: This computer at a port the line does not say, an address it does not say at all, and a
#: socket ``bash`` opens itself.
_SOMEWHERE: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:localhost|127\.[\d.]+|\[::1\]|0\.0\.0\.0)['\", ]*[:,][^/\w]{0,4}[${]"
    r"|(?:^|[\s'\"=/@])\$[^\s'\"/]*/+api/"
)
_SHELL_SOCKET: Final[re.Pattern[str]] = re.compile(r"/dev/tcp/")
_UNSPELLED: Final[re.Pattern[str]] = re.compile(r"[$*{\[]")
#: A route, and right behind a port one of the app's sockets outside ``/api``.
_ROUTE: Final[re.Pattern[str]] = re.compile(
    r"(?i)/+(?:a|%[46]1)(?:p|%[57]0)(?:i|%[46]9)/[^\s'\"`<>|\\,;)]*"
    r"|(?:(?<=:\d{4})|(?<=:\d{5}))/ws(?![\w.-])[^\s'\"`<>|\\,;)]*"
)
_METHOD: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:^|\s)(?:-[Xm] ?|(?:--request|--method|-method)[ =])['\"]?"
    r"(get|head|post|put|patch|delete)\b"
)
#: Data goes along, or a word for a changing request stands there (``http POST``, ``.put(``).
_CHANGES: Final[re.Pattern[str]] = re.compile(
    r"(?:^|\s)-(?:[a-zA-Z]*[dFT]|-(?:data|json|form|post-|body-|upload-file)|[Bb]ody|InFile)"
    r"|(?i:\b(?:post|put|patch|delete)\b)|\b(?:urlopen|Request)\s*\([^()]*,|\.request\s*\("
    r"|\b(?:data|json)\s*=|\bmethod['\"]?\s*[=:]|(?:^|\s)-X ?\$"
)


def runs_code(name: str) -> bool:
    return re.sub(r"\d[\d.]*$", "", name) in _INTERPRETERS


def reaches_the_app(calls: Iterable[Sequence[str]]) -> set[str]:
    """What the calls of one line do to the app past the check of its own command line."""
    plain = [call for call in calls if call[0] is not ENTER and call[0] is not LEAVE]
    later = [one for call in plain if _starts_elsewhere(call) for one in _handed_over(call)]
    found = {"app_control"} if _drops_the_mark(plain) else set()
    if found or later:
        for told in filter(None, map(app_command, [*plain, *later])):
            if is_the_persons(told):
                found.add("persons_alone")
            elif asks_first(told):
                found.add("app_control")
    line = " ".join(word for call in plain for word in call)
    return found.union(*(_talks_to_it(call, line) for call in [*plain, *later]))


def _drops_the_mark(calls: Sequence[Sequence[str]]) -> bool:
    """Whether a call names it, or takes every variable from the app's command line behind it."""
    cleared = next((at for at, call in enumerate(calls) if _clears(call)), len(calls))
    return any(map(_names_the_mark, calls)) or any(map(app_command, calls[cleared:]))


def _in_front(call: Sequence[str]) -> list[str]:
    """What stands in front of the program: wrappers and the variables set for it."""
    return list(call[: len(call) - len(_tokens(call)[0])])


def _names_the_mark(call: Sequence[str]) -> bool:
    """``unset MARK``, ``MARK= program``, ``env -u MARK``, and code that names it."""
    before = _in_front(call)
    inner = call[len(before) :] or call
    return any(map(_MARK.search, before if _normalize_word(inner[0]) in _ONLY_TEXT else call))


def _clears(call: Sequence[str]) -> bool:
    """``env -i``, ``exec -c``, ``setpriv --reset-env``, ``unset $name``."""
    front = [*_in_front(call), *(call if _normalize_word(call[0]) in _CLEARS else ())]
    names = [_normalize_word(word) for word in front]
    return any(
        name in names and any(map(clears.fullmatch, front[names.index(name) + 1 :]))
        for name, clears in _CLEARS.items()
    )


def _starts_elsewhere(call: Sequence[str]) -> bool:
    if _normalize_word(call[0]) == "ssh":
        return any(map(_THIS_COMPUTER.fullmatch, call[1:]))
    return any(_normalize_word(word) in _ELSEWHERE for word in (*_in_front(call), call[0]))


def _handed_over(call: Sequence[str]) -> Iterator[Sequence[str]]:
    """The calls of the app's command line, an HTTP client or code in what ``ssh``, ``tmux
    new``, ``at`` and their like are told to run."""
    texts = [*(word for word in call[1:] if re.search(r"\s", word)), getattr(call, "fed", "")]
    told = [call[1:], *(one for text in texts for one in program_calls(text))]
    starts = ((one, at) for one in told for at, word in enumerate(one) if _is_read(word))
    for one, at in islice(starts, _MAX_NAMED):
        yield one[at:]


def _is_read(word: str) -> bool:
    name = _normalize_word(word)
    return _NAMES_IT.search(word) is not None or name in HTTP_PROGRAMS | _SOCKETS or runs_code(name)


def _talks_to_it(call: Sequence[str], line: str) -> set[str]:
    """A request to the app's own address: by an HTTP client, a raw socket, or code."""
    name, text = _normalize_word(call[0]), _sent(call, line)
    named = _APP_NAMED.search(text) is not None or _names_it_in_code(call, text)
    here = named or re.search(rf"(?<!\d)(?:{_own_ports()})(?!\d)", text) is not None
    if not here and not _SOMEWHERE.search(text):
        return set()
    routes = list(dict.fromkeys(re.sub("^/+", "/", route) for route in _ROUTE.findall(text)))
    methods = _methods(text)
    if len(routes) > _MAX_NAMED or any(
        _is_kept(method, route, sure=here) for route in routes for method in methods
    ):
        return {"persons_alone"}
    unread = name in _SOCKETS and not routes and "-z" not in call
    return {"app_control"} if here and (named or unread or methods != ["GET"]) else set()


def _sent(call: Sequence[str], line: str) -> str:
    """What a call that can send a request says about it, ``""`` for any other. What a socket
    of the shell itself is sent stands somewhere in the ``line``."""
    if any(map(_SHELL_SOCKET.search, call)):
        return line
    name = _normalize_word(call[0])
    if runs_code(name) or name in HTTP_PROGRAMS or name in _SOCKETS:
        return " ".join([*call[1:], getattr(call, "fed", "")])
    return ""


def _names_it_in_code(call: Sequence[str], text: str) -> bool:
    """Not ``python -m pytest -k get_control_key``, which only picks a test by its name."""
    if call[1:2] == ("-m",) and not _NAMES_IT.match("".join(call[2:3])):
        return any("(" in word and _APP_IN_CODE.search(word) for word in call[3:])
    return _APP_IN_CODE.search(text) is not None


def _methods(text: str) -> list[str]:
    """The methods a request may have, as far as its text says."""
    told = sorted({word.upper().replace("HEAD", "GET") for word in _METHOD.findall(text)})
    if told and "--next" not in text:
        return told
    return ["POST", "PUT", "PATCH", "DELETE"] if _CHANGES.search(text) else ["GET"]


def _own_ports() -> str:
    from dodaios.core.runtime_refs import get_api_base_url

    ports = {_DEFAULT_PORT, urlsplit(get_api_base_url() or "").port}
    return "|".join(str(port) for port in ports if port)


def _is_kept(method: str, route: str, *, sure: bool) -> bool:
    """Whether the app keeps this from the assistant, or the person blocked it: asked of the
    running app, and without one of the list alone. A route that only the shell or ``curl``
    can spell out counts, unless it is one route whatever stands there. Not ``sure`` that
    it goes to the app, only a route the app has counts."""
    from dodaios.app_actions.catalog import assistant_refusal, has_route, is_excluded
    from dodaios.cli_ctl.client import NEEDS_A_YES, OWN_READS
    from dodaios.core.route_safety import route_path
    from dodaios.core.runtime_refs import get_web_app

    path = unquote(urlsplit(route).path)
    if method == "GET" and route_path(path) in OWN_READS:
        return False
    if (sure or path.startswith("/api/")) and is_excluded(route_path(path), "WS"):
        return True  # no request, but a socket of the app answers there
    app = get_web_app()
    if app is None:
        return sure and is_excluded(route_path(path), method)
    if not sure and not has_route(app, method, route_path(path)):
        return False
    return any(
        assistant_refusal(app, method, one, cli=True) not in (None, NEEDS_A_YES)
        or method != "GET" and _UNSPELLED.search(one) and not has_route(app, method, one)
        for one in {path, route_path(path)}
    )


__all__ = ["HTTP_PROGRAMS", "reaches_the_app", "runs_code"]
