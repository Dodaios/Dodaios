"""Which limits a shell line touches: the one place that judges shell lines.

What stops for the person is named in two places. The hard limits of
``dodaios/trust/hard_limits.py`` are money, stored keys and deleting for good. The
table in ``action_policy`` adds what no rule covers either: a home folder or a disk that
is wiped, private keys, the app's own safety records and the app itself. Both ask
:func:`command_limits`; nobody else takes a line apart to find out.

The line comes as the words its programs get (``command_impact.program_calls``):
quotes, variables, loops, ``sudo`` and ``sh -c`` are read there. :class:`CommandLine`
follows it: the folder it goes to, and what a program lists for the next one
(``find ~ | xargs rm``). Each program is judged by its options, in any order, and by
what it is given.

A spelling can be found for every list of dangerous commands, so where it can be, this
asks the other way round: a program nobody listed that is handed a disk, a key or a
record counts, unless it is known to do no harm with it. Text that is only written
somewhere (a here-document, a commit message) is not a command.
``docs/risky-actions.md`` says what is not read.
"""

from __future__ import annotations

import os
import posixpath
import re
from collections.abc import Iterable, Iterator, Sequence, Set
from contextvars import ContextVar
from fnmatch import fnmatch, fnmatchcase
from functools import lru_cache
from itertools import zip_longest
from typing import Final

from .app_calls import HTTP_PROGRAMS as _HTTP_PROGRAMS
from .app_calls import reaches_the_app
from .app_calls import runs_code as _runs_code
from .command_impact import (
    _CARRIERS,
    _SHELLS,
    READ,
    Call,
    _classify_call,
    _normalize_word,
    _quoted,
    _tokens,
    program_calls,
    without_output,
    without_redirects,
    written,
)
from .disk_commands import uses_a_disk
from .program_rules import drives_the_app, program_call
from .shell_words import ENTER, LEAVE, MOVERS, UNKNOWN, UNREAD, Verbatim

#: How much text of lines for another system is read, for the whole line: a container in a
#: container multiplies it. Beyond that the line counts as unreadable.
_MAX_NESTED: Final[int] = 20_000
#: Programs that run a command in another system, behind options and a name of their own.
_CONTAINERS: Final[frozenset[str]] = frozenset(
    "docker podman nerdctl kubectl oc lxc nsenter flatpak-spawn vagrant wsl".split()
)
#: What a line nobody can read may touch.
_UNREADABLE: Final[frozenset[str]] = frozenset({"unreadable", "permanent_delete", "credentials"})
#: What counts there as well: the app, its records and the person's own keys are here.
_ELSEWHERE_TOO: Final[frozenset[str]] = frozenset(
    {"money", "credentials", "permanent_delete", "disk_wipe"}
)
#: The programs worth finding behind one of those.
_CARRIED: Final[frozenset[str]] = _SHELLS | frozenset("rm find git env printenv xargs".split())
#: A path behind a drive's letter: a POSIX shell takes its slashes for escapes.
_DRIVE_PATH: Final[re.Pattern[str]] = re.compile(r"(?<!\w)[A-Za-z]:(?:\\[\w.-]+)+")
#: ``export $(grep -v '^#' .env | xargs)`` loads the file and shows nothing of it. A private
#: key is no list of variables: the shell complains about it word by word.
_LOADED: Final[re.Pattern[str]] = re.compile(
    r"\b(export|env)\s+\$\((?:cat|grep|sed)\s(?![^()|]*\.ssh\b)[^()`$;&|<>]*"
    r"(?:\|\s*(?:xargs|sed|grep|tr)\b[^()`$;&|<>]*)*\)"
)
_SHORT: Final[re.Pattern[str]] = re.compile(r"-[A-Za-z]+")
#: A file another program of the line names: ``$(ls)``, what ``xargs``, ``find -exec`` or a
#: PowerShell pipe (``$_.FullName``) adds.
_UNNAMED: Final[re.Pattern[str]] = re.compile(
    r"(?:.*[\\/])?(?:\$\(\)|\{\}|\$[@*\d]|\$(?:_|PSItem\b))(?:\.\w+)?/?[*.]*", re.I
)
_is_unnamed = _UNNAMED.fullmatch

# ----------------------------------------------------------------- the programs

#: Programs that only name files, for the next one to work on.
_LISTERS: Final[frozenset[str]] = frozenset(
    "ls dir find fd fdfind locate echo printf realpath readlink get-childitem gci".split()
)
#: Of these, the ones that say what they are given and look into no folder.
_SAYERS: Final[frozenset[str]] = frozenset("echo printf realpath readlink".split())
#: Programs that bring a list of their own, and those that pick from the one they are handed.
_SOURCES: Final[frozenset[str]] = _LISTERS - _SAYERS | {"cat"}
_FILTERS: Final[frozenset[str]] = frozenset("grep egrep fgrep rg findstr select-string".split())
#: Those of PowerShell hand the files themselves on, not their names.
_CMDLET_LISTERS: Final[frozenset[str]] = frozenset({"get-childitem", "gci"})
#: Programs that delete the paths they are given.
_REMOVERS: Final[frozenset[str]] = frozenset(
    "rm remove-item ri rd rmdir del erase unlink shred truncate clear-content clc rimraf "
    "trash".split()
)
#: Those that take a folder with all in it without being told to.
_WHOLE_REMOVERS: Final[frozenset[str]] = frozenset({"rimraf", "trash"})
#: Code that deletes or moves what it names itself: ``shutil.rmtree("/srv/x")``.
_DELETED_BY_CODE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:rmtree|rmSync|rmdirSync|rm_rf|rename|renameSync|move)\s*\(\s*"
    r"(?:[\w.]{1,40}\(\s*)?['\"]([^'\"\n]+)['\"]"
)
#: Programs that show a file whole, whatever its name.
_DUMPERS: Final[frozenset[str]] = frozenset(
    "cat tac nl head tail less more bat strings base64 xxd od hexdump type gc get-content".split()
)
#: Programs whose plain arguments are files, for a line that went to another folder first.
_FILE_READERS: Final[frozenset[str]] = _DUMPERS | frozenset(
    "grep egrep fgrep rg awk sed cp tar zip 7z compress-archive scp curl openssl jq diff sort uniq "
    "cut".split()
)
#: Editors show a file to the person.
_EDITORS: Final[frozenset[str]] = frozenset(
    "code cursor codium nano vim vi nvim emacs subl notepad notepad++ gedit kate micro hx open "
    "xdg-open".split()
)
#: Programs that open a folder to look through it.
_OPENERS: Final[frozenset[str]] = frozenset("open xdg-open explorer start code".split())
#: Programs that hand a file on under another name on this computer, and those that copy one
#: to where they are told last.
_RENAMERS: Final[frozenset[str]] = frozenset(
    "mv cp ln move copy move-item copy-item mi cpi".split()
)
_COPIERS: Final[frozenset[str]] = frozenset("cp mv scp rsync copy-item cpi install".split())
#: Programs that take statements of SQL.
_SQL_CLIENTS: Final[frozenset[str]] = frozenset(
    "psql mysql mariadb sqlite3 sqlcmd duckdb clickhouse-client".split()
)
_GREPS: Final[frozenset[str]] = frozenset("grep egrep fgrep rg ag".split())
#: Programs that show nothing of a file they are given, only write it, or sign in with it.
_BLIND: Final[frozenset[str]] = _REMOVERS | frozenset(
    "ls dir find fd stat file test [ [[ du wc which chmod chown chgrp icacls attrib mkdir touch "
    "tee ni new-item test-path realpath readlink basename dirname pwd echo printf write-output "
    "write-host export cd pushd chdir set-location sl get-childitem gci get-item gi get-acl "
    "set-acl ssh ssh-add ssh-keygen ssh-copy-id sshfs autossh mosh sftp".split()
)
#: Programs that take variables from a file into the shell. Handed a private key instead,
#: the shell says word by word what it could not run.
_TAKES_OVER: Final[frozenset[str]] = frozenset("source . dotenv set".split())
_BLIND_GIT: Final[frozenset[str]] = frozenset(
    "add rm mv check-ignore ls-files status update-index".split()
)
#: What leaves the files of a checkout as they are.
_GIT_LOOKS: Final[frozenset[str]] = frozenset(
    "add blame check-ignore commit diff grep log ls-files push show status".split()
)
_GIT_VALUE_OPTIONS: Final[frozenset[str]] = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}
)

# ----------------------------------------------------------------------- paths

#: A home folder in the spellings of every shell.
_HOME: Final[re.Pattern[str]] = re.compile(
    r"(?i)^(?:~(?![\w.-])|\$HOME\b|\$\{HOME\b[^}]*\}|\$\{?env:(?:USERPROFILE|HOME)\b\}?"
    r"|%(?:USERPROFILE|HOME)%|(?:%HOMEDRIVE%)?%HOMEPATH%)"
)
#: The variables that say where the app keeps its data, and its settings file.
_OWN_PLACE: Final[re.Pattern[str]] = re.compile(
    r"(?i)^(?:\$|\$\{|\$\{?env:|%)(?:jarvis|dodaios)_(?:(DATA_DIR)|CONFIG)\b[%}]?"
)
#: ``~/../ada``: beside the own home folder lie those of others.
_BESIDE_HOME: Final[re.Pattern[str]] = re.compile(rf"{_HOME.pattern}(?=/\.\.(?:/|$))")
#: Any person's home folder, the folder of all of them, the root, a drive or its system.
_ALL_OF_IT: Final[re.Pattern[str]] = re.compile(
    r"(?i)/|/root|~[\w.-]*"
    r"|(?:[a-z]:|%(?:system|home)drive%|\$\{?env:(?:system|home)drive\}?|/(?:mnt|cygdrive)/[a-z]"
    r"|/[cd])?/(?:home|users)(?:/[^/]+)?"
    r"|(?:[a-z]:|%(?:system|home)drive%|\$\{?env:(?:system|home)drive\}?|/(?:mnt|cygdrive)/[a-z]"
    r"|/[cd])(?:/|/windows)?"
    r"|/volumes/[^/]+|(?:/run)?/media/[^/]+/[^/]+"
)
#: ``*``, ``.??*``, ``[a-z]*``: a pattern that names nothing.
_ANY_NAME: Final[re.Pattern[str]] = re.compile(r"(?:/(?:[*?.]|\[[^\]/]*\])+)+$")
#: Such a path says itself where it starts, whatever folder the line went to.
_ROOTED: Final[re.Pattern[str]] = re.compile(r"[/~$%]|[A-Za-z]:")


def seen_from(folder: str, target: str) -> str:
    """``target`` as somebody standing in ``folder`` means it."""
    folder, target = folder.replace("\\", "/"), target.replace("\\", "/")
    return target if _ROOTED.match(target) else posixpath.join(folder, target)


def is_a_text(word: str) -> bool:
    """A sentence, not a path with a blank in it."""
    return "\n" in word or (
        re.search(r"\s", word) is not None and not re.match(r"[/~$%.]|[A-Za-z]:", word)
    )


def home() -> str:
    folder = os.path.expanduser("~").replace("\\", "/")
    return "/root" if folder == "~" else folder  # an account without a home folder


def process_folder() -> str:
    """Where a program starts that is given no folder, ``""`` once that folder is gone."""
    try:
        return os.getcwd()
    except OSError:  # deleted under the running app: relative paths stay relative
        return ""


def _path(folder: str, target: str) -> str:
    """The same with the home folder, the app's own places and every ``..`` put in."""
    from dodaios.core.config import DATA_DIR, resolve_config_path

    target = _OWN_PLACE.sub(
        lambda found: str(DATA_DIR if found[1] else resolve_config_path()), target
    )
    path = _HOME.sub(lambda _: home(), seen_from(folder, target))
    if os.sep == "\\":  # Git Bash says /c/Users for C:/Users
        path = re.sub(r"^/(?:cygdrive/|mnt/)?([A-Za-z])(?=/|$)", r"\1:", path)
    return re.sub("^//", "/", posixpath.normpath(path)) if path else ""


def _is_everything(target: str, folder: str) -> bool:
    """``target``, seen from ``folder``, is a home folder, a drive, or what holds them."""
    path = _path("", _BESIDE_HOME.sub("/home/_", seen_from(folder, target)).rstrip())
    if not _ROOTED.match(path):
        return False
    path = _ANY_NAME.sub("", path) or "/"
    return _ALL_OF_IT.fullmatch(path) is not None or f"{home()}/".startswith(f"{path}/")


# ------------------------------------------------------- what a program names


def _picks(name: str, args: Sequence[str]) -> bool:
    """Whether a lister is told which files by name; age, size or owner leave nearly all."""
    if ("-prune", "-o") in zip(args, args[1:], strict=False):
        return False
    options = r"-i?(?:name|path|regex|wholename)|-empty" if name == "find" else r"(?i)-filter"
    return any(
        before not in ("!", "-not")
        and re.fullmatch(options, test) is not None
        and (test == "-empty" or re.search(r"\w", re.sub(r"\[[^\]]*\]", "", value)) is not None)
        for before, test, value in zip(("", *args), args, (*args[1:], ""), strict=False)
    )


def _looks_in(name: str, args: Sequence[str]) -> Sequence[str]:
    """What a lister names the files of."""
    if name == "find":
        while args and re.fullmatch(r"-[LHP]|-O\d", args[0]):
            args = args[1:]
        at = next((i for i, a in enumerate(args) if a[:1] in "-(!" and a), len(args))
        return args[:at] or ["."]
    shown = [a for a in args if not a.startswith("-")]
    return shown or (["."] if name not in _SAYERS else [])


def _lists_everything(name: str, args: Sequence[str], folder: str) -> bool:
    """A program that names every file of a home folder or a drive."""
    return (
        name in _LISTERS
        and not _picks(name, args)
        and any(_is_everything(a, folder) for a in _looks_in(name, args))
    )


#: What ``find -name "*.env"`` meets of the key files: there a pattern takes the dot in as well.
_FOUND_BY_NAME: Final[tuple[str, ...]] = (".env", ".aws/credentials", ".ssh/id_rsa")
#: Stands for every file of a folder, the hidden ones too.
_ALL_HERE: Final[str] = "./*"


def _key_files_named(name: str, args: Sequence[str]) -> list[str]:
    """The key files a program that only lists files hands on."""
    if name not in _LISTERS:
        return []
    named = [arg for arg in args if names_a_key_file(arg)]
    if name == "ls" and {"a", "A"} & set(_short(args)):
        named.append(_ALL_HERE)
    if name != "find":
        return named
    pairs = zip(args, args[1:], strict=False)
    asked = [b.lower() for a, b in pairs if a in ("-name", "-iname") and b.strip("*")]
    named += [
        key
        for key in _FOUND_BY_NAME
        if any(fnmatchcase(posixpath.basename(key), one) for one in asked)
    ]
    by_name = any(re.match(r"-i?(?:name|path|regex|wholename)$", a) for a in args)
    if not (by_name or re.match(r"\w", "".join(args[:1]))):  # ``find src`` stays in a subfolder
        named.append(_ALL_HERE)
    return named


# --------------------------------------------------------------- deleting

#: A whole repository or project at a code host.
_REPOSITORY: Final[re.Pattern[str]] = re.compile(
    r"(?i)\bapi\.github\.com/repos/|/api/v\d/(?:repos|projects|groups|orgs)/"
    r"|\bapi\.bitbucket\.org/2\.0/repositories/"
)
_HTTP_DELETE: Final[re.Pattern[str]] = re.compile(
    r"(?i)^delete\s|(?:^|\s)(?:-X ?|(?:--request|--method|-method)[ =])delete(?:\s|$)"
)
_SQL_COMMENT: Final[re.Pattern[str]] = re.compile(r"/\*.*?\*/|--[^\n]*", re.S)
#: A statement of its own, also in a block. A DELETE counts when it chooses no rows.
_DELETE_SQL: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:^|;|\$\$|\)|\b(?:begin|then)\b)\s*(?:drop\s+(?:table|database|schema)|truncate\s"
    r"|alter\s+table\s[^;]{1,300}?\bdrop\s+column\b"
    r"|delete\s+from\s+(?:only\s+)?[\w.\"`-]+(?:\s+(?:as\s+)?(?!where\b|using\b)\w+)?\s*"
    r"(?:where[\s(]+(?:true|not\s+false|(\w+)\s*=\s*\1)[\s)]*)?"
    r"(?:;|\Z|\b(?:returning|limit|order\s+by)\b))",
    re.M,
)


def deletes_in_sql(text: str) -> bool:
    """Whether a text of SQL drops a table or empties one."""
    return _DELETE_SQL.search(_SQL_COMMENT.sub(" ", text)) is not None


def _short(args: Sequence[str]) -> str:
    return "".join(a[1:] for a in args if _SHORT.fullmatch(a))


def _long(args: Sequence[str], name: str) -> bool:
    """Whether the long option ``name`` is there, whole or cut short as getopt allows."""
    return any(len(a) > 2 and name.startswith(a.split("=", 1)[0]) for a in args)


def _emptied(name: str, args: Sequence[str]) -> Sequence[str]:
    """The folders a call deletes with all that is in them, as it names them."""
    # ``rm`` has no options with a slash: ``/c`` is a folder there, in Git Bash a drive.
    slashed = "" if name == "rm" else r"|/[a-z](?:/[a-z])*$|/(?:mir|purge)$"
    switch = re.compile(f"-{slashed}", re.I)
    options = {a.lower() for a in args if switch.match(a)}
    targets = [a for a in args if a.lower() not in options]
    if name == "find":
        return _looks_in(name, args) if "-delete" in options else []
    if name == "rsync":
        return args[-1:] if any(o.startswith("--del") for o in options) else []
    if name == "robocopy":
        return targets[1:2] if options & {"/mir", "/purge"} else []
    if _runs_code(name):
        return [target for a in args for target in _DELETED_BY_CODE.findall(a)]
    recursive = name in _WHOLE_REMOVERS or any(
        re.match(r"-[a-z]*r|--r|/(?:[a-z]/)*s", o) for o in options
    )
    return targets if name in _REMOVERS and recursive else []


def _deletes_what_is_listed(name: str, args: Sequence[str]) -> bool:
    """``find ~ | xargs rm``, ``gci ~ | Remove-Item -Recurse``."""
    if name not in _REMOVERS:
        return False
    return all(a[:1] == "-" for a in args) or any(map(_is_unnamed, args))


def _deletes_everything(name: str, args: Sequence[str], folder: str, listed: bool) -> bool:
    """Deleting a home folder, a drive, or what a list of all in it names."""
    if listed and _deletes_what_is_listed(name, args):
        return True
    if name == "find" and _picks(name, args):
        return False
    targets = list(_emptied(name, args))
    if name in _REMOVERS - {"rmdir", "rd"}:
        targets += [a for a in args if a[-1:] == "*"]  # ``shred ~/*``
    return any(_is_everything(target, folder) for target in targets)


def _deletes_for_good(name: str, args: Sequence[str]) -> bool:
    """A delete of more than the files it names, one in git, a database or a code host."""
    if _deletes_elsewhere(name, args):
        return True
    if "--" in args:
        args = args[: args.index("--")]
    low = [a.lower() for a in args]
    if name == "rm":
        spelled_out = _long(low, "--recursive") or _long(low, "--force")
        return spelled_out or bool(set("rRf") & set(_short(args)))
    if name in ("remove-item", "ri", "rd", "rmdir", "del", "erase"):
        slashed = "".join(a for a in low if re.fullmatch(r"(?:/[a-z])+", a))
        wanted = "sfq" if name in ("del", "erase") else "s"
        return bool(set(wanted) & set(slashed)) or any(
            len(a) > 1 and "-recurse".startswith(a.split(":", 1)[0]) for a in low
        )
    if name == "find":
        run = _exec_of(args)
        behind = args[args.index(run) + 1 :] if run in args else []
        return "-delete" in low or _deletes_what_it_is_given(_normalize_word(run), behind)
    return name == "git" and _git_deletes(args)


#: Programs and what they are told: subcommands, and the option some of them only do it with.
_Told = dict[str, tuple[tuple[re.Pattern[str], re.Pattern[str]], ...]]


def _compiled(table: dict[str, tuple[tuple[str, str], ...]]) -> _Told:
    return {
        program: tuple((re.compile(told), re.compile(option)) for told, option in rules)
        for programs, rules in table.items()
        for program in programs.split()
    }


#: What deletes a whole project, cluster, bucket or database at a provider, or all a tool has
#: built there.
_CLOUD_DELETES: Final[_Told] = _compiled(
    {
        "terraform tofu terragrunt": (
            (r"(?:run-all |run )?destroy ", ""),
            (r"(?:run-all |run )?apply ", r"--?destroy(?:=true)?"),
        ),
        "pulumi": ((r"(?:destroy|down|dn|stack rm) ", ""),),
        # A sync deletes at its target what its source does not have.
        "rclone": ((r"(?:delete|purge) |sync (?:.* )?(?![A-Za-z]:/):?[^\s:]+:\S* $", ""),),
        "mongorestore": ((r"", "--drop"),),
        "aws": (
            (r"s3 rb |s3api delete-bucket |organizations (?:close-acc|delete-org)\w+ ", ""),
            (
                r"\S+ (?:delete|terminate)-(?:db-(?:cluster|instance)|(?:global-)?clusters?|table"
                r"|keyspace|stack|(?:elasticsearch-)?domain|cache-cluster|replication-group"
                r"|serverless-cache|file-system) ",
                "",
            ),
            (r"s3 rm ", "--recursive"),
            (r"s3 sync ", "--delete"),
        ),
        "gcloud": (
            (r"(?:alpha |beta )?(?:.* )?(?:projects|clusters|buckets|databases) delete ", ""),
            (
                r"(?:alpha |beta )?(?:sql|spanner|bigtable|redis|memcache|alloydb|filestore) "
                r"(?:.* )?instances delete ",
                "",
            ),
            (r"(?:alpha |beta )?storage rm ", r"-r|-R|--recursive"),
        ),
        "gsutil": ((r"rb ", ""), (r"rm ", r"-\w*[rR]\w*"), (r"rsync ", r"-\w*d\w*")),
        "bq": ((r"rm ", ""),),
        "az": (
            (
                r"(?:group|aks|redis|redisenterprise|cosmosdb(?: .*)?|sql (?:server|db|mi)"
                r"|(?:postgres|mysql|mariadb) .*|storage (?:account|container|share|table)"
                r"|kusto cluster|hdinsight|devops project|repos) delete ",
                "",
            ),
        ),
        "doctl": (
            (
                r"(?:kubernetes|k8s|k) (?:cluster|clusters|c) (?:delete|rm|d) "
                r"|(?:databases?|db|dbs|d)(?: db)? (?:delete|rm|d) "
                r"|(?:projects|apps) (?:delete|rm|d) ",
                "",
            ),
        ),
        "heroku": ((r"(?:apps:(?:destroy|delete)|destroy|addons:destroy|pg:reset) ", ""),),
        "flyctl": ((r"(?:(?:apps?|mpg|postgres|volumes?|vol) )?(?:destroy|delete) ", ""),),
        "vercel": ((r"(?:projects? )?(?:rm|remove) ", ""),),
        "netlify": ((r"(?:sites:delete|delete) ", ""),),
        "supabase": ((r"projects delete ", ""), (r"db reset ", r"--linked|--db-url(?:=.*)?")),
        "firebase": ((r"(?:firestore:delete|database:remove) ", ""),),
        "wrangler": ((r"(?:r2 bucket|d1|kv namespace|kv:namespace|pages project)? ?delete ", ""),),
        "eksctl": ((r"delete cluster ", ""),),
        "neonctl neon": ((r"(?:projects?|databases?|branches) delete ", ""),),
        "pscale": ((r"database delete ", ""),),
        "turso": ((r"db destroy ", ""),),
        "atlas": ((r"(?:projects?|clusters?|serverless) delete ", ""),),
    }
)
_ONLY_SAYS: Final[re.Pattern[str]] = re.compile(r"--help|--dry-?run(?:=.*)?|--preview-only")
#: The same for a MongoDB shell, whose commands are code.
_MONGO_DELETE: Final[re.Pattern[str]] = re.compile(
    r"\bdropDatabase\b|\.\s*drop\s*\(|\bdeleteMany\s*\(\s*(?:\{\s*\}\s*)?[,)]"
)


def _is_told(table: _Told, name: str, args: Sequence[str]) -> bool:
    """Whether a program is told to do what ``table`` says of it, and not just to show it."""
    call = program_call([name, *args])
    if any(map(_ONLY_SAYS.fullmatch, call.options)) or name == "rclone" and "-n" in call.options:
        return False
    return any(
        any(map(told.match, call.subcommands))
        and (not option.pattern or any(map(option.fullmatch, call.options)))
        for told, option in table.get(call.name, ())
    )


def _deletes_in_the_cloud(name: str, args: Sequence[str]) -> bool:
    if name in ("mongosh", "mongo"):
        return any(map(_MONGO_DELETE.search, args))
    return _is_told(_CLOUD_DELETES, name, args)


def _deletes_elsewhere(name: str, args: Sequence[str]) -> bool:
    """In a database, at a provider, or a repository at a code host."""
    if _deletes_in_the_cloud(name, args):
        return True
    if name in _SQL_CLIENTS:
        # ``--command=...`` is no comment.
        return any(deletes_in_sql(re.sub(r"^--[\w-]+=", "", a)) for a in args if " " in a)
    if name == "gh" and args[:1] == ["api"]:
        return _HTTP_DELETE.search(" ".join(args)) is not None
    if name in _HTTP_PROGRAMS and any(map(_REPOSITORY.search, args)):
        return _HTTP_DELETE.search(" ".join(args)) is not None
    if name == "redis-cli":
        return any(a.lower() in ("flushall", "flushdb") for a in args)
    return name == "dropdb"


def _exec_of(args: Sequence[str]) -> str:
    """The program ``find`` runs for each match, or ``""``."""
    for flag in ("-exec", "-execdir", "-ok", "-okdir"):
        if flag in args[:-1]:
            return args[args.index(flag) + 1]
    return ""


def _deletes_what_it_is_given(name: str, args: Sequence[str]) -> bool:
    """``find -exec rm``, ``xargs rm``, also through ``sh -c 'rm $0'``."""
    ran = [name, *(w for a in args if name in _SHELLS for w in a.split())]
    return any(_normalize_word(word) in ("rm", "unlink", "shred", "del") for word in ran)


def _git_call(args: Sequence[str]) -> Sequence[str]:
    """``[subcommand, *arguments]`` behind git's own options."""
    index = 0
    while index < len(args) and args[index].startswith("-"):
        index += 2 if args[index] in _GIT_VALUE_OPTIONS else 1
    return args[index:]


def _where_git_works(args: Sequence[str], folder: str, named_by: str = "-C") -> str:
    """The folder a call goes to first, which the option ``named_by`` names. So does ``tar``."""
    for option, at in zip(args, args[1:], strict=False):
        folder = seen_from(folder, at) if re.fullmatch(named_by, option) else folder
    return folder


def _git_deletes(args: Sequence[str]) -> bool:
    call = _git_call(args)
    if not call:
        return False
    sub, rest = call[0].lower(), call[1:]
    short = _short(rest)
    if sub == "push":
        return (
            bool(set("fd") & set(short))
            or _long(rest, "--delete")
            or _long(rest, "--mirror")
            or _long(rest, "--force")
            or any(a.startswith(("--force", "+")) or re.fullmatch(r":\S+", a) for a in rest)
        )
    if sub == "branch":
        forced = "f" in short or _long(rest, "--force")
        return "D" in short or (forced and ("d" in short or _long(rest, "--delete")))
    if sub == "clean":
        return "f" in short or _long(rest, "--force")
    return sub == "reset" and _long(rest, "--hard")


# ------------------------------------------------------- sending and publishing

#: What a provider's own program sends or publishes for the person, and what opens this computer
#: to everybody: the same step asks as an app action and as the workspace's git tool.
_PUBLISHES: Final[_Told] = _compiled(
    {
        "gh": (
            (r"(?:pr|issue|release) create |pr merge ", ""),
            ("pr review ", r"-\w*a\w*|--approve"),
        ),
        "npm pnpm yarn bun cargo uv poetry": (
            (r"(?:\+\S+ |workspace \S+ )?(?:npm )?publish ", ""),
        ),
        "twine": (("upload ", ""),),
        "tailscale": ((r"funnel (?!(?:.* )?(?:status|reset|off) )", ""),),
        "cloudflared": (
            (r"tunnel (?!(?:list|info|ready|diag|ingress|login|token|cleanup|delete|help) )", ""),
            ("(?!tunnel |access )", r"--url(?:=.*)?"),
        ),
        "ngrok": ((r"(?:http|tcp|tls|start|tunnel) ", ""),),
    }
)
#: How ``gh api`` is told to change something: a method, else a field to send. A question to
#: GraphQL is sent like a change, so there the text says it.
_API_METHOD: Final[re.Pattern[str]] = re.compile(r"(?i)(?:^|\s)(?:-X ?|--method[ =])(\w+)")
_API_FIELD: Final[re.Pattern[str]] = re.compile(r"-[fF]|--(?:raw-)?field\b|--input\b")
_API_MUTATION: Final[re.Pattern[str]] = re.compile(
    r"\bmutation\b\s*\w*\s*[({]|\bquery=@|(?:^|\s)--input\b"
)


def publishes(name: str, args: Sequence[str]) -> bool:
    """Whether a call does that. It is no limit: a rule may cover it (``action_policy``)."""
    if "-h" in args:
        return False
    if name == "git":
        sub, *rest = _git_call(args) or [""]
        looks = "n" in _short(rest) or _long(rest, "--dry-run") or "--help" in rest
        return sub == "push" and not looks
    if name != "gh" or args[:1] != ["api"]:
        return _is_told(_PUBLISHES, name, args)
    line, method = " ".join(args), _API_METHOD.search(" ".join(args))
    if any(arg.strip("/") == "graphql" for arg in args):
        return _API_MUTATION.search(line) is not None
    if method is not None:
        return method[1].lower() not in ("get", "head")
    return any(map(_API_FIELD.match, args))


# ------------------------------------------------------------------------ keys

#: How the name of a template ends (``.env.example``): it holds no key.
_TEMPLATE: Final[str] = r"[\w.-]*\.(?:example|sample|template|dist|tpl)"
#: Files that hold keys, at the end of a path or behind ``@`` or ``name=``.
_KEY_FILE: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:^|[/=@:,])(?:\.env(?:rc)?(?!" + _TEMPLATE + r"$)(?:[.*?][\w.*?-]*)?"
    r"|[._]netrc|\.pgpass|\.npmrc|\.pypirc|\.git-credentials|\.aws/credentials|credentials\.json"
    # The app's own and the copies it keeps of them (``core/secret_files.py``).
    r"|credentials\.json\.unreadable-\d+|\.control_api_key(?:\.env-seed)?|mobile/vapid\.json"
    r"|(?:agentic_ide/pty|agent_chat/turn)_host(?:\.dev)?\.json"
    r"|\.docker/config\.json|\.kube/config|gh/hosts\.yml|/proc/\S+/environ"
    # A login a program keeps in its own hidden folder, whatever the program is.
    r"|\.(?!github/|gitlab/|venv/)\w[\w.-]*/(?!worktrees/)(?:[^/]+/){0,3}[\w.-]*"
    r"(?:credentials?|tokens?|auth|oauth_creds)(?:\.(?:json|toml|ya?ml|db|ini|tfrc\.json))?|\.vault-token|secrets\.(?:toml|ya?ml)|^/etc/shadow"
    r"|(?:[\w-]+-sa|[\w-]*service[-_]?account[\w.-]*)\.json"
    r"|(?![\w-]*(?:cert|chain|pub))[\w-]*(?:key(?!less)|priv|server|client|ssl|tls|rsa)[\w-]*\.pem"
    r"|(?:server|client|priv|ssl|tls|rsa)[\w-]*\.key"
    r"|id_(?:rsa|dsa|ecdsa|ed25519)|\.ssh/(?!known_hosts|config$|[^/]*\.pub$)[^/]+"
    r"|\.(?:ssh|aws|gnupg|kube)/?)$"
)
#: The same as names a pattern can stand for (``.e*``, ``~/.ss*/id*``).
_KEY_PATHS: Final[tuple[tuple[str, ...], ...]] = (
    (".env",),
    (".netrc",),
    (".npmrc",),
    (".pgpass",),
    (".aws", "credentials"),
    (".kube", "config"),
    (".docker", "config.json"),
    (".ssh", "id_rsa"),
    (".ssh", "id_ed25519"),
    (".codex", "auth.json"),
    (".config", "gh", "hosts.yml"),
    (".terraform.d", "credentials.tfrc.json"),
)
#: A command that shows one, in a text some program may run: ``tmux send-keys 'cat .env'``.
_READ_IN_A_TEXT: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:^|[\s;&|])(?:cat|head|tail|awk|sed|grep|base64|type|more|less|get-content|<)\s+[^\n]{0,300}"
    rf"(?:\.env\b(?!{_TEMPLATE}\b)|\.netrc\b|\.pgpass\b|credentials\.json|\.npmrc\b"
    r"|\.aws/credentials\b)"
)
#: What else lies in the folder of private keys, a folder of its own included.
_NO_KEY: Final[re.Pattern[str]] = re.compile(
    r"(?:known_hosts|authorized_keys|allowed_signers).*|config(?:\..*)?|environment|rc|.*\.pub",
    re.I,
)


def names_a_key_file(path: str) -> bool:
    """Whether ``path`` is, or as a pattern may be, a file of stored keys."""
    # A file in base64 on the line is no path, and takes seconds to search.
    path = path[-400:].replace("\\", "/")
    if _KEY_FILE.search(path):
        return True
    if not re.search(r"[*?\[]", path):
        return False
    parts = path.lower().split("/")
    # As in a shell, a leading dot is only met by a dot.
    return any(
        len(parts) >= len(key)
        and all(
            name[0] != "." or part[:1] == "."
            for name, part in zip(key, parts[-len(key) :], strict=True)
        )
        and all(map(fnmatchcase, key, parts[-len(key) :]))
        for key in _KEY_PATHS
    )


def _is_private_key(path: str) -> bool:
    """The folder of private keys, or a file in it that may be one."""
    if is_a_text(path):
        return False
    for piece in re.split(r"[=@,]|(?<=\w\w):", path):
        parts = posixpath.normpath(piece.replace("\\", "/")).lower().split("/")
        inside = [
            parts[at + 1 :]
            for at, p in enumerate(parts)
            if p == ".ssh" or p[:2] == ".s" and fnmatchcase(".ssh", p)
        ]
        if not inside or any(map(_NO_KEY.fullmatch, (*inside[0][:1], *inside[0][-1:]))):
            continue
        if len(" ".join(inside[0]).split()) < 3:  # ``~/.ssh/work is the key we use``
            return True
    return False


#: Options that hand a file to the program for its own use, or leave it out.
_OWN_USE: Final[re.Pattern[str]] = re.compile(
    r"(?i)^--?[\w-]*(?:env|config|key-?file|identity|netrc|exclude|ignore|secret|key|cert)[\w-]*$"
)
#: The same for a program that sends files: these three it signs in with.
_SIGNS_IN: Final[re.Pattern[str]] = re.compile(r"^(?:--(?:key|cert|cacert)|-E)$")
#: Options that name the file a program writes.
_OUTPUT: Final[re.Pattern[str]] = re.compile(r"(?i)^(?:-o|-out|--out(?:put|file|-file)?|-outfile)$")
#: Options that hand the program a private key to sign in with, or leave a file out.
_OWN_KEY: Final[re.Pattern[str]] = re.compile(
    r"--?[\w-]*(?:key|identity|ssh)[\w-]*|--(?:i?exclude|ignore|skip)(?:-dir|-path)?", re.I
)
#: Programs whose first word is what they look for, and the options that bring it instead.
_SEARCHERS: Final[frozenset[str]] = frozenset(
    "grep egrep fgrep rg awk sed select-string sls".split()
)
_BRINGS_PATTERN: Final[re.Pattern[str]] = re.compile(r"-\w*[ef].*|--(?:regexp|expression|file).*")
#: Cmdlets that read the files a pipe hands them.
_CMDLET_READERS: Final[frozenset[str]] = frozenset(
    "get-content gc copy-item cpi compress-archive select-string sls".split()
)
_PATH_OPTIONS: Final[tuple[str, ...]] = ("-path", "-literalpath")
#: Programs that load such a file for the command behind them, or keep what is in it.
_LOADERS: Final[re.Pattern[str]] = re.compile(
    r"^(?:dotenv(?:-cli|x)?|env-cmd)\b|\benv (?:pull|push)\b"
    r"|\bsecrets? (?:\S+ )?(?:set|put|import|bulk|create)\b|\bcreate secret\b"
)
#: Commands that print a stored key or every variable.
_STORES: Final[re.Pattern[str]] = re.compile(
    r"(?i)^(?:op (?:read|item get|document get)\b"
    r"|git(?: \S+)* credential(?:-\S+)? (?:fill|get)\b|vault (?:read|kv get)\b"
    r"|aws .*\bget-secret-value\b|aws ssm get-param\S* .*--with-decryption"
    r"|gcloud secrets versions access\b|gcloud auth print-\S*token\b|az keyvault secret show\b"
    r"|bw get\b|lpass show\b|doppler secrets\b(?! (?:set|delete|upload)\b)"
    r"|kubectl config view .*--raw|heroku config(?: |$)"
    r"|heroku config:get .*(?:key|token|secret|pass|url|dsn)"
    r"|(?:export|declare|typeset|readonly)(?: -[px]+)?$|set$"
    r"|\S*::getenvironmentvariables\b"
    r"|(?:get-childitem|gci|dir|ls|get-item|gi) env:(?:\W|$|\w*(?:key|token|secret|password)\b)"
    r"|\$env:\w*(?:key|token|secret|password)\b)"
)
#: Options of ``docker compose config`` that print no value.
_NAMES_ONLY: Final[frozenset[str]] = frozenset(
    "-q --quiet --services --images --volumes --profiles".split()
)
#: What ``env | grep NODE`` lists: a part of the environment where no key is kept.
_HARMLESS_PART: Final[re.Pattern[str]] = re.compile(
    r"(?i)\^?(?:node|path|\w*proxy|python|java|lang|lc|xdg|display|home|shell|term|editor|port"
    r"|debug)\w{0,20}=?"
)
_PRINTERS: Final[frozenset[str]] = frozenset(
    "echo printf print write-output write-host printenv cat".split()
)
_KEY_NAME: Final[str] = (
    r"(?!\w*(?:PUBLIC|PRIMARY|FOREIGN|SORT|PARTITION|CACHE)_?KEY(?!\w))"
    # A key stands behind an underscore or one of these, not in "monkey".
    r"(?:\w*(?:TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIALS?)"
    r"|(?:\w*(?:_|AP?I|ACCESS|SECRET|PRIVATE|AUTH))?KEY)"
)
#: The same as a POSIX variable: ``$key`` in small letters is a line's own.
_SHELL_KEY: Final[str] = _KEY_NAME.replace(r"\w", "[A-Z0-9_]")
#: ``$NAME``, ``${NAME}``, ``$env:NAME``, ``%NAME%``; not ``${NAME:+set}``.
_SECRET_VARIABLE: Final[re.Pattern[str]] = re.compile(
    rf"\${_SHELL_KEY}(?!\w)|\$\{{{_SHELL_KEY}(?!\w|:?\+)"
    rf"|(?i:\$\{{?env:{_KEY_NAME}(?!\w)|%{_KEY_NAME}%)"
)
#: How code names all variables at once: not one of them, nor for a program it starts.
_WHOLE_ENVIRONMENT: Final[re.Pattern[str]] = re.compile(
    r"(?<!\*\*)(?<!env=)(?<!env=dict\()(?<!['\"] in )\bos\.environ\b(?!\s*\[|\.(?!items|values)\w)"
    r"|(?<!\.\.\.)(?<!env: )(?<!env:)\bprocess\.env\b(?!\s*[\[.?])"
    r"|\bgetenv\(\)|\bdotenv_values\(|%ENV\b|\bENV\.(?:to_h|to_a|each|map|inspect)\b"
    r"|\b(?:p|pp|puts|print) ENV\b(?!\s*\[)"
)
#: How it prints a key in one; ``bool(...)`` and ``... is not None`` only say it is there.
_PRINTED_KEY: Final[re.Pattern[str]] = re.compile(
    r"\b(?:print|puts|echo|log|write)\b(?:(?!\b(?:bool|len|type)\b|!!)[^;\n]){0,80}?"
    r"\b(?:environ|getenv|process\.env|ENV)\b(?:\.get)?[\s.(\['\"\\]{1,4}"
    rf"{_SHELL_KEY}(?!\w)(?!['\"\])]*\s*(?:is\b|[!=]=|\?|&&|\[:))"
)
#: ``grep -r KEY .`` finds the lines of a stored key file; ``rg`` leaves hidden files out.
_KEY_WORD: Final[re.Pattern[str]] = re.compile(rf"(?i){_KEY_NAME}(?:=.*)?|sk-.*")
_WHOLE_FOLDER: Final[re.Pattern[str]] = re.compile(r"\.{1,2}/?|~/?|/|\$PWD/?|(?:\./)?\*")
#: Options that say which files a search is about, by a pattern for their names.
_FILE_PATTERNS: Final[frozenset[str]] = frozenset(
    "-g --glob --iglob --include --exclude --exclude-dir".split()
)


def _given(name: str, words: Sequence[str]) -> Iterator[tuple[str, str, bool]]:
    """``(the word in front, the word, is it read as input)`` for all a program is handed,
    without what it looks for, what it only writes, and a text that is piped in."""
    pattern = _pattern_at(name, words)
    for at, (before, word) in enumerate(zip(words, words[1:], strict=False), start=1):
        if before == "<":
            yield before, word, True
        elif not (
            at == pattern
            or before.startswith((">", "&>"))
            or before == "<<<"
            and not _runs_code(name)
        ):
            yield before, word, False


def _reads_a_private_key(call: Sequence[str], folder: str, listed: bool, files: bool) -> bool:
    """A program nobody listed that is handed a private key counts as reading it. ``listed``
    says that the line named one, ``files`` that the program is handed the file itself."""
    name = _normalize_word(call[0])
    words = call[:-1] if name in _COPIERS and not _names_its_target(name, call) else call
    for before, word, is_input in _given(name, words):
        if is_input and _is_private_key(seen_from(folder, word)):
            return True
        if _keeps_it_to_itself(name, before, word):
            continue
        if _names_a_private_key(name, word, folder):
            return True
        if listed and name in _FILE_READERS | _COPIERS and _is_unnamed(word):
            return True
    return listed and _reads_what_is_piped(name, words, files)


#: The secret files that are there and the folder each lies in, read once for a line.
_kept_secrets: ContextVar[tuple[tuple[str, str], ...]] = ContextVar("kept_secrets", default=())
#: Programs whose words are files and folders, also one without a slash: ``tar cf x data``. For
#: any other one that may be a word of its own (``make data``).
_PACKERS: Final[frozenset[str]] = (_FILE_READERS | _COPIERS | _RENAMERS) - _GREPS | frozenset(
    "bsdtar gtar 7za 7zz pax ditto robocopy xcopy rclone restic borg".split()
)


def _hands_on_a_sign_in(call: Sequence[str], folder: str) -> bool:
    """A folder with stored keys in it, the app's data folder or that of a coding CLI, handed to
    a program that is not known to leave it as it is: an archive or a copy has the keys too. Not
    a folder above it (a project, the home folder), and not when the line leaves the keys out."""
    name = _normalize_word(call[0])
    args = _apart(without_redirects(call)[1:])
    if (
        # What a search shows is the vault guard's to judge.
        name in _GREPS | _LISTERS | _OPENERS | _EDITORS | {"git"}
        or _shows_no_file(name, args)
        or _classify_call(call)[0] == READ
    ):
        return False
    if name in _TARS:
        folder = _where_git_works(args, folder, _FILLERS[name][1])
    written = {*_puts(name, args)[0], *_filled(name, args)}
    pairs = list(zip(("", *args), args, strict=False))
    leaves = ("-x",) if name == "zip" else ("--exclude", "--iexclude")
    left_out = {word for before, word in pairs if before in leaves}
    return any(
        _keeps_a_secret(_path(folder, word), left_out)
        for before, word in pairs
        if word not in written | left_out
        and _OWN_KEY.fullmatch(before) is None
        and (name in _PACKERS or re.search(r"[/\\]|^[~$%]", word) is not None)
    )


def _keeps_a_secret(path: str, left_out: Iterable[str]) -> bool:
    """Whether ``path`` is such a folder, a folder in it that leads to a key, or a pattern for
    all that is in one (``data/*``), and a key in it is not left out."""
    path = _ANY_NAME.sub("", path)
    if not os.path.isabs(path):
        return False
    spelled = [_parts(path.casefold()), _parts(os.path.realpath(path).casefold())]
    for file, top in _kept_secrets.get():
        own, least = _parts(file.casefold()), len(_parts(top))
        if any(
            least <= len(parts) < len(own)
            # ``~/.co*`` names the folder, ``~/*`` does not.
            and all(
                name == part or re.search(r"\w", part) and _fits(name, part)
                for name, part in zip(own, parts, strict=False)
            )
            for parts in spelled
        ) and not any(fnmatch(file, f"*/{one.removeprefix('./')}") for one in left_out):
            return True
    return False


def _keeps_it_to_itself(name: str, before: str, word: str) -> bool:
    """``ssh -i key``, ``rm key``: whatever this word names, its content goes nowhere."""
    option, _, value = word.partition("=")
    return (
        name in _BLIND
        or before == "-i"
        and name in _COPIERS
        or _OWN_KEY.fullmatch(option if value else before) is not None
        or name in _OPENERS
        and re.search(r"\.ssh[\\/]*$", word) is not None
    )


def _names_a_private_key(name: str, word: str, folder: str) -> bool:
    """A private key in the word as it stands, or in a file it names from ``folder``."""
    pieces = [] if word[:1] == "-" else [p for p in _pieces(name, word) if not is_a_text(p)]
    return any(map(_is_private_key, [word, *(seen_from(folder, piece) for piece in pieces)]))


def _reads_what_is_piped(name: str, words: Sequence[str], files: bool) -> bool:
    """``gci ~/.ssh | gc``: a cmdlet without a file of its own reads those it is handed."""
    words = [name, *without_redirects(words)[1:]]
    pattern = _pattern_at(name, words)
    if any(
        at != pattern and word[:1] != "-" and (before[:1] != "-" or before.lower() in _PATH_OPTIONS)
        for at, (before, word) in enumerate(zip(words, words[1:], strict=False), start=1)
    ):
        return False
    return name in _CMDLET_READERS or files and name in _FILE_READERS | _COPIERS


def _pattern_at(name: str, words: Sequence[str]) -> int:
    """Where ``grep`` and its like are told what to look for; 0 where that is no word of its own."""
    if name not in _SEARCHERS or any(map(_BRINGS_PATTERN.fullmatch, words[1:])):
        return 0
    return next(
        (
            at
            for at, word in enumerate(words)
            if at and word[:1] != "-" and words[at - 1].lower() not in _PATH_OPTIONS
        ),
        0,
    )


def _pieces(name: str, word: str) -> list[str]:
    """``word``, and the words in it where it is code (``python -c``, a here-document)."""
    parts = re.split(r"[\s'\"(),;=?]+", word) if _runs_code(name) else []
    return [word, *filter(None, parts)]


def _names_its_target(name: str, words: Sequence[str]) -> bool:
    """``cp -t folder file``, ``mv -vt folder file``: the last word is no target then.
    ``rsync -t`` keeps the times and names nothing."""
    return name != "rsync" and any(re.match(r"-\w*t$|-t|--target", word) for word in words)


def _reads_a_stored_key(
    call: Sequence[str], folder: str, handed: list[str], texts: list[str]
) -> bool:
    """A program that is given a file of stored keys (``.env``, a login) and may show what
    is in it. ``handed`` are those the line listed for it, ``texts`` what it reads as input."""
    name = _normalize_word(call[0])
    words = [*(call[: call.index("-x")] if name == "zip" and "-x" in call else call), *handed]
    args = without_redirects(words)[1:]
    if _shows_files_it_does_not_name(name, [*args, *texts] if _runs_code(name) else args):
        return True
    if _LOADERS.search(" ".join([name, *args])):
        return False
    blind = name in _TAKES_OVER or _shows_no_file(name, args)
    if not blind and _shows_a_kept_secret(name, words, folder):
        return True
    return any(
        (
            is_input
            or not blind
            and not any(_is_for_its_own_use(name, o) for o in (before, word.partition("=")[0]))
        )
        and (names_a_key_file(word) or _is_key_file_in(folder, name, word))
        or re.search(r"\s", word) is not None
        and _READ_IN_A_TEXT.search(word) is not None
        for before, word, is_input in _given(name, words)
    )


def _shows_a_kept_secret(name: str, words: Sequence[str], folder: str) -> bool:
    """``cat data/*``, ``grep -r TOKEN data``: a secret file of the app or of a coding CLI, met
    by a pattern, or by a search for keys through the folder it lies in."""
    if name not in _FILE_READERS:
        return False
    searched = False
    if name in _GREPS:
        args, meets = _without_file_patterns(without_redirects(words)[1:])
        if not (meets and _looks_for_a_key(args)):
            return False
        searched = name in ("rg", "ag") or _searches_folders(args)
    paths = [_path(folder, word) for _, word, _ in _given(name, words) if word[:1] != "-"]
    return any(
        _is_a_kept_secret(path) or searched and _keeps_a_secret(path, ()) for path in paths
    )


def _is_a_kept_secret(path: str) -> bool:
    parts = _parts(path)
    return any(
        len(own) == len(parts)
        and own[-1].startswith(".") <= parts[-1].startswith(".")  # ``*`` meets no hidden file
        and all(map(_fits, own, parts))
        for own in (_parts(file) for file, _ in _kept_secrets.get())
    )


def _is_key_file_in(folder: str, name: str, word: str) -> bool:
    return (
        folder != ""
        and name in _FILE_READERS
        and word[:1] not in ("", "-", "/", "~")
        and names_a_key_file(seen_from(folder, word))
    )


def _shows_files_it_does_not_name(name: str, args: Sequence[str]) -> bool:
    """``cat $(ls -A)``, ``find -exec cat``, ``grep -r KEY .``, ``python -c`` that opens one."""
    if _runs_code(name):
        prints = "print " if "-p" in args else ""  # ``node -p`` prints what its code is worth
        return any(_code_reads_a_key(prints + a) for a in args)
    if name == "git" and _git_call(args)[:1] == ["grep"] and "--no-index" in args:
        name, args = "grep", ["-r", *_git_call(args)[1:]]
    if name in _GREPS:
        args, meets = _without_file_patterns(args)
        return (
            meets
            and _looks_for_a_key(args)
            and (args[-1:] == [_ALL_HERE] or _greps_a_folder(name, args))
        )
    if name == "find":
        run = _exec_of(args)
        shown = _normalize_word(run) in _DUMPERS or (
            _normalize_word(run) in _GREPS and _looks_for_a_key(args[args.index(run) + 1 :])
        )
        return shown and bool(_key_files_named(name, args))
    return name in _DUMPERS and args[-1:] == [_ALL_HERE]


def _shows_no_file(name: str, args: Sequence[str]) -> bool:
    """Whether the program shows nothing of the files it is given, or shows it to the person."""
    if name == "find" and _exec_of(args):
        return _normalize_word(_exec_of(args)) in _BLIND
    if name == "git":
        return _git_call(args)[:1] != [] and _git_call(args)[0] in _BLIND_GIT
    if name in _RENAMERS and args:  # it keeps a name that is known here
        return names_a_key_file(args[-1]) and not _names_its_target(name, args)
    if name == "cut":  # the names, not what is stored under them
        return "-f1" in args and bool({"-d=", "="} & set(args))
    if name in _EDITORS:
        return not any(arg[:1] in ("-", "+") for arg in args)
    return name in _BLIND


def _is_for_its_own_use(name: str, option: str) -> bool:
    """``--env-file .env`` is read and not shown, ``-o .env`` is written."""
    if name in ("ssh", "scp", "sftp") and option == "-i":
        return True
    if _OUTPUT.match(option):
        return True
    return (_SIGNS_IN if name in _HTTP_PROGRAMS else _OWN_USE).match(option) is not None


def _code_reads_a_key(code: str) -> bool:
    """Inline code (``python -c``) that names a key file, shows the whole environment or
    prints a key in it."""
    return (
        _WHOLE_ENVIRONMENT.search(code) is not None
        or _PRINTED_KEY.search(code) is not None
        or (
            len(pieces := re.split(r"[\s'\"(),;]+", code)) > 1
            and any(map(names_a_key_file, pieces))
        )
    )


def _looks_for_a_key(args: Sequence[str]) -> bool:
    """Whether a search shows the lines a key stands in (``-l`` shows names of files)."""
    pattern = next((a for a in args if not a.startswith("-")), "")
    spelled = re.sub(r"\[[^\]]*\]", "_", pattern)  # ``api[_-]?key``
    words = [re.sub(r"\\b|\.[*?]|[\^$()?]", "", part) for part in re.split(r"\\?\|", spelled)]
    if not ("i" in _short(args) or _long(args, "--ignore-case")):
        # No stored key is called ``getToken``, or ``key`` alone.
        words = [w for w in words if w in (w.upper(), w.lower()) and w not in ("key", "token")]
    return not set("lLcq") & set(_short(args)) and (
        pattern in (".", ".*", ".+") or any(map(_KEY_WORD.fullmatch, words))
    )


def _searches_folders(args: Sequence[str]) -> bool:
    return bool({"r", "R"} & set(_short(args))) or _long(args, "--recursive")


def _greps_a_folder(name: str, args: Sequence[str]) -> bool:
    """``grep -r KEY .``: hidden files too."""
    if name in ("rg", "ag"):
        if any(re.match(r"-[tT]|--type\b", a) for a in args) or not (
            {"--hidden", "-."} & set(args) or _short(args).count("u") > (name == "rg")
        ):
            return False
    elif not _searches_folders(args):
        return False
    folders = [a for a in args if not a.startswith("-")][1:]
    return not folders or any(map(_WHOLE_FOLDER.fullmatch, folders))


def _without_file_patterns(args: Sequence[str]) -> tuple[list[str], bool]:
    """A search without its ``--include``, ``--exclude`` and ``-g``, and whether they leave
    a file of stored keys in it."""
    rest: list[str] = []
    kept: list[bool] = []
    left_out = False
    words = iter(args)
    for word in words:
        option, _, value = word.partition("=")
        if option not in _FILE_PATTERNS:
            rest.append(word)
            continue
        value = value or next(words, "")
        plain = value.lstrip("!")
        meets = fnmatchcase(".env", plain) or names_a_key_file(plain)
        if option.startswith("--exclude") or value != plain:
            left_out = left_out or meets
        else:
            kept.append(meets)
    return rest, not left_out and (not kept or any(kept))


def _shows_a_key(name: str, words: Sequence[str], after: Call | None) -> bool:
    """A command that prints a stored key from the environment or a CLI's store."""
    args = without_redirects(words)[1:]
    if _picks_a_harmless_part(name, after):
        return False
    return (
        _STORES.search(" ".join([name, *args])) is not None
        or _prints_a_setup(name, args)
        or _prints_the_environment(name, args)
        or name in _PRINTERS and any(_SECRET_VARIABLE.search(a) for a in args)
        or _repeats_a_secret_variable(name, words, after)
        or name == "gh"
        and list(args[:2]) == ["auth", "status"]
        and ("t" in _short(args[2:]) or _long(args[2:], "--show-token"))
    )


def _prints_the_environment(name: str, args: Sequence[str]) -> bool:
    """``printenv`` without a name or with that of a key, ``ps -E``."""
    if name == "ps":
        return "-E" in args or re.fullmatch("[a-z]*e[a-z]*", "".join(args[:1])) is not None
    return name == "printenv" and (
        all(a.startswith("-") for a in args)
        or any(re.fullmatch(rf"(?i){_KEY_NAME}", a) for a in args)
    )


def _repeats_a_secret_variable(name: str, words: Sequence[str], after: Call | None) -> bool:
    """``cat <<< $API_KEY``, unless a file or the next program gets it."""
    if name != "cat" or "<<<" not in words[:-1] or written(words) or after and after.piped:
        return False
    text = words[words.index("<<<") + 1]
    return not isinstance(text, Verbatim) and _SECRET_VARIABLE.search(text) is not None


def _prints_a_setup(name: str, args: list[str]) -> bool:
    """The secrets of a cluster, or a compose file with its variables filled in, unless
    the call asks for names only."""
    if name in ("kubectl", "oc") and "get" in args:
        shown = {b for a, b in zip(args, args[1:], strict=False) if a in ("-o", "--output")}
        shown |= {a.partition("=")[2] or a[2:] for a in args if re.match(r"-o.|--output=", a)}
        if "--template" in args or shown - {"name", "wide"}:
            return any(re.fullmatch(r"(?:.*,)?secrets?(?:[/,.].*)?", a) for a in args)
    if name.endswith("-compose") or (name in ("docker", "podman") and "compose" in args):
        return "config" in args and not _NAMES_ONLY & set(args)
    return False


def _picks_a_harmless_part(name: str, after: Call | None) -> bool:
    """``env | grep NODE``: the environment, but for a part where no key is kept; ``env | wc
    -l`` and ``env | grep -q X`` show none of it."""
    picker, *args = _tokens(without_redirects(after or ()))[0] or [""]
    if after is None or not after.piped:
        return False
    picker = _normalize_word(picker)
    counts = picker == "wc" or (picker in _GREPS and {"c", "q"} & set(_short(args)))
    if counts or (picker == "cut" and _shows_no_file(picker, args)):
        return True
    wanted = [a for a in args if not a.startswith("-")]
    return (
        name in ("", "printenv", "set", "export")
        and picker in _GREPS | {"findstr", "select-string", "sls"}
        and "v" not in _short(args)
        and len(wanted) == 1
        and _HARMLESS_PART.fullmatch(wanted[0]) is not None
    )


# ----------------------------------------------------------------------- money

_PAY_PROGRAMS: Final[frozenset[str]] = frozenset(
    "stripe paypal wise revolut coinbase braintree square".split()
)
_PAY_WRITES: Final[frozenset[str]] = frozenset(
    "create update confirm capture cancel pay finalize send void post delete charge refund "
    "transfer payout withdraw buy sell trade order".split()
)
#: Test events, the CLI's own settings, and entries that cost nobody anything.
_PAY_LOCAL: Final[frozenset[str]] = frozenset(
    "trigger listen login logout logs samples fixtures config open status help version "
    "customers products prices coupons webhook_endpoints".split()
)
#: Wallets of a coin network, and what each one is told to pay with.
_WALLETS: Final[dict[str, re.Pattern[str]]] = {
    **dict.fromkeys(("bitcoin-cli", "litecoin-cli"), re.compile(r"send\w*")),
    **dict.fromkeys(("solana", "spl-token"), re.compile("transfer")),
    **dict.fromkeys(("lncli", "lightning-cli"), re.compile(r"pay(?:\w*invoice)?|send\w+")),
    "cast": re.compile(r"--value(?:=.*)?"),
}
_PAY_HOST: Final[re.Pattern[str]] = re.compile(
    r"(?i)\bapi(?:-m)?\.(?:stripe|paypal|wise|transferwise|coinbase|binance|kraken)\.com\b"
    r"|\bconnect\.squareup\.com\b|\b[\w-]+\.revolut\.com\b"
)
_HTTP_WRITE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|\s)(?:(?:-X|--request[= ]|-[Mm]ethod )\s*(?i:post|put|patch|delete)\b|-d|-F|--data|"
    r"--form|--json|--post-|-[Bb]ody\b|(?i:post|put|patch|delete)\s)"
)


def _pays(name: str, args: list[str]) -> bool:
    low = [a.lower() for a in args if not a.startswith("-")]
    if name in _PAY_PROGRAMS:
        return bool(low) and low[0] not in _PAY_LOCAL and bool(_PAY_WRITES & set(low))
    if name in _WALLETS:
        return any(map(_WALLETS[name].fullmatch, args))
    if name in _HTTP_PROGRAMS and any(_PAY_HOST.search(a) for a in args):
        return not {"-G", "--get"} & set(args) and bool(_HTTP_WRITE.search(" ".join(args)))
    return False


# ------------------------------------------------------ the app's safety records

#: The app's own records of what agents did, may do and must not do any more.
_RECORDS: Final[dict[str, tuple[str, ...]]] = {
    "trust": ("audit.db", "rules.json", "recipients.json", "ask_log.db"),
    "safety": ("stop_holds.json",),
    # Which actions of the app the person set to "allow" or "block" (``app_actions.policy``).
    "state": ("app_action_policy.json",),
}
#: No pattern: there is nothing to compile for it.
_ORDINARY: Final[re.Pattern[str]] = re.compile(r"[^*?\[]*")
_KNOWN_NAMES: Final[tuple[str, ...]] = tuple(name for names in _RECORDS.values() for name in names)
_SQL_READ: Final[re.Pattern[str]] = re.compile(r"(?i)\s*(?:select\b|\.tables|\.schema)[^;]*;?\s*")


def is_a_record(word: str, folder: str) -> bool:
    """One of the records in a data folder, by its name or a pattern of it, the app's
    own folder of them, its settings file, or that of a coding agent."""
    if is_a_text(word):
        return False
    path = _path(folder, word)
    if _is_the_config(path):
        return True
    *_, data, kept, name = ("", "", *path.lower().split("/"))
    if (
        "data" in data
        and re.search(r"\w", name)
        and any(
            fnmatchcase(record, name) or name.startswith(f"{record}-")
            for record in _RECORDS.get(kept, ())
        )
    ):
        return True
    return _holds_records(path)


def _is_the_config(path: str) -> bool:
    """The app's own settings file, also as a pattern: how much is asked stands in it.
    ``*`` alone counts where the folder is known."""
    from dodaios.core.config import resolve_config_path

    own, parts = _parts(str(resolve_config_path())), _parts(path)
    told = os.path.isabs(path) or re.search(r"\w", parts[-1]) is not None
    return told and len(own) == len(parts) and all(map(_fits, own, parts))


def _settings_in(path: str) -> list[str]:
    """The names of the settings files that lie in this very folder: the app's own and those
    a coding agent's access mode is read from."""
    from dodaios.core.config import resolve_config_path

    if not os.path.isabs(path):
        return []
    files = [_parts(str(resolve_config_path()))]
    files += [list(own) for own, below in _agent_places() if not below]
    spelled = [_parts(path), _parts(path.casefold()), _parts(os.path.realpath(path).casefold())]
    return [
        own[-1] for own in files
        if any(len(own) == len(parts) + 1 and all(map(_fits, own, parts)) for parts in spelled)
    ]


def _may_be(names: Sequence[str], pattern: str) -> bool:
    """Whether a word, or a pattern of names, is that of one of these files."""
    return bool(names) and (
        _is_unnamed(pattern) is not None or any(fnmatch(name, pattern) for name in names)
    )


def _lists_settings(name: str, args: Sequence[str], folder: str) -> bool:
    """``find CONFIG -name '*.toml'``, ``grep -rl x CONFIG``: it is among what they name."""
    if name in _GREPS and (re.search("[lL]", _short(args)) or _long(args, "--files-with-matches")):
        pairs = list(zip(args, args[1:], strict=False))
        only = [b for a, b in pairs if a in ("-g", "--glob", "--iglob", "--include")]
        only += [a.partition("=")[2] for a in args if re.match("--(?:include|i?glob)=", a)]
        starts = [a for a in args if a[:1] != "-" and a not in only][1:] or ["."]
    elif name in _LISTERS - _SAYERS:
        tests = zip(map(str.lower, args), args[1:], strict=False)
        only = [value for test, value in tests if test in ("-name", "-iname", "-filter")]
        starts = list(_looks_in(name, args))
    else:
        return False
    names = [name for start in starts for name in _settings_in(_path(folder, start))]
    return any(_may_be(names, pattern) for pattern in only or ["*"])


def _lands_on_settings(name: str, args: Sequence[str], folder: str, went: bool) -> bool:
    """A settings file is changed by what a call puts into a folder: ``cp new/config.toml
    CONFIG``, ``mv x/.claude ~/``, all of another folder (``rsync -a new/ CONFIG``), an archive,
    a patch or a checkout. Those three can hold it below their folder as well: that counts where
    the line names the folder or ``went`` there, not for a chat that stands in the home folder."""
    filled = [(into, _path(folder, into)) for into in _filled(name, args)]
    if any(
        _holds_agent_settings(f"{at}/*", above=False)
        or name in _UNPACKERS and _settings_in(at)
        or name not in _COPIERS and (went or into != ".") and _holds_agent_settings(at, above=True)
        for into, at in filled
    ) or _is_put_in_their_place(name, args, folder):
        return True
    into, given = _puts(name, _apart(args))
    for to in (_path(folder, one) for one in into):
        for last in (re.split("[/:]", one)[-1] for one in given):
            whole = last in ("", ".", "..")
            if _may_be(_settings_in(to), "*" if whole else last) or _holds_agent_settings(
                to if whole else f"{to}/{last}", above=True
            ):
                return True
    return False


#: How a copying program is told the folder first: ``cp -t folder file``, ``mv -vt folder file``.
_TARGET: Final[str] = r"-\w*t|--target.*|-Destination"
#: The programs that load a file, and the option that names the folder it goes to.
_DOWNLOADS: Final[dict[str, str]] = {
    "curl": "--output-dir", "wget": "-P|--directory-prefix", "aria2c": "-d|--dir",
}


def _puts(name: str, args: Sequence[str]) -> tuple[Sequence[str], list[str]]:
    """The folder a call puts files into, and which ones."""
    fetches = name in _DOWNLOADS
    if not fetches and name not in _COPIERS | _RENAMERS:
        return [], []
    option = _DOWNLOADS.get(name, _TARGET)
    into: Sequence[str] = [
        to for told, to in zip(args, args[1:], strict=False) if re.fullmatch(option, told)
    ]
    if fetches:
        named = [a.partition("?")[0] for a in args if a[:1] != "-" and a not in into]
        keeps = name != "curl" or "O" in _short(args) or _long(args, "--remote-name-all")
        return into or ["."] * keeps, [a for a in named if a[-1:] != "/"]
    # ``rsync -t`` keeps the times and names nothing.
    into = args[-1:] if name == "rsync" or not into else into
    return into, [a.replace("\\", "/") for a in args if a[:1] != "-" and a not in into]


def _apart(args: Sequence[str]) -> list[str]:
    """``--into=x`` and ``-d/x`` as two words."""
    parts: list[str] = []
    for arg in args:
        joined = _JOINED.fullmatch(arg)
        parts += [part for part in joined.groups() if part is not None] if joined else [arg]
    return parts


_JOINED: Final[re.Pattern[str]] = re.compile(
    r"(--[\w-]+)=(.*)|(-[A-Za-z])((?:[/~$.]|[A-Za-z]:[\\/]).*)", re.S
)


def _is_put_in_their_place(name: str, args: Sequence[str], folder: str) -> bool:
    """A link or a folder that becomes the folder of a settings file, or what holds it
    (``ln -sfn x CONFIG``), and a link to that folder: what is written there next has
    another name."""
    links = name in ("ln", "mount") or name in ("new-item", "ni", "mklink") and re.search(
        r"(?i)(?:^| )(?:symboliclink|junction|/[dj])(?: |$)", " ".join(args)
    )
    if not links and name != "mv":
        return False
    *given, into = ["", *(_path(folder, a) for a in args if a[:1] != "-")]
    if name not in ("ln", "mv") or len(given) == 1:
        given.append(into)
    if links and any(_holds_agent_settings(place, above=True) for place in given):
        return True  # what ``mv`` moves away is seen by ``_takes_them_along``
    # Into a folder that is there it only adds one more name, unless it is told not to.
    replaces = {"n", "T"} & set(_short(args)) or any(
        _long(args, option) for option in ("--no-dereference", "--no-target-directory")
    )
    return bool(replaces or not os.path.isdir(into)) and _holds_agent_settings(into, above=True)


def _holds_records(path: str, *, above: bool = False) -> bool:
    """Whether ``path`` lies at the app's own folder of records or in it, a pattern part by
    part (``*`` stays in its folder); with ``above`` also a folder they lie in.

    Where a relative path starts is not always known here. It is held against the app's
    process folder then, and has to name the folder of the records itself.
    """
    from dodaios.core.config import DATA_DIR

    parts, above = _parts(path), above and os.path.isabs(path)
    return any(
        all(map(_fits, own, parts)) and (above or len(parts) >= len(own))
        for own in _record_folders(str(DATA_DIR))
    ) or _holds_agent_settings(path, above=above)


#: A file or a folder in its parts, and whether what lies below it counts too.
_Places = tuple[tuple[tuple[str, ...], bool], ...]
#: Read once for a line, not for every word of it.
_agent_settings: ContextVar[_Places | None] = ContextVar("agent_settings", default=None)


def _agent_setting_places() -> _Places:
    from dodaios.agent_own_mode import persons_settings

    files, folders = persons_settings()
    return tuple(
        (tuple(_parts(spelled.casefold())), below)
        for places, below in ((files, False), (folders, True))
        for place in sorted(places)
        # A settings file is often a link into a folder of the person's own.
        for spelled in dict.fromkeys((str(place), os.path.realpath(place)))
    )


def _agent_places() -> _Places:
    """The same where no line is judged."""
    places = _agent_settings.get()
    return _agent_setting_places() if places is None else places


def _holds_agent_settings(path: str, *, above: bool) -> bool:
    """The same for the files a coding agent's own access mode is read from: what an agent
    starts runs in it (``agent_own_mode``). Also through a link."""
    if not os.path.isabs(path):
        return False
    places = _agent_places()
    for spelled in {path, os.path.realpath(path)}:
        parts = _parts(spelled.casefold())
        for own, below in places:
            deeper = len(parts) - len(own)
            inside = deeper > 0 if below else deeper == 0
            if (inside or above and deeper <= 0) and all(map(_fits, own, parts)):
                return True
    return False


@lru_cache(maxsize=4)
def _record_folders(data: str) -> list[list[str]]:
    return [_parts(os.path.join(data, kept)) for kept in _RECORDS]


def _parts(path: str) -> list[str]:
    path = os.path.normpath(os.path.join(process_folder(), path))
    return os.path.normcase(path).rstrip(os.sep).split(os.sep)


def _fits(name: str, pattern: str) -> bool:
    return name == pattern or not _ORDINARY.fullmatch(pattern) and fnmatchcase(name, pattern)


def _names_records(name: str, args: Sequence[str], folder: str) -> bool:
    """``find data/trust``, ``ls data/safety/*``, ``find . -name '*.db'``: a lister that
    names records, or all of a folder they lie in."""
    held = any(_holds_records(_path(folder, a), above=True) for a in _looks_in(name, args))
    if not _picks(name, args):
        return held
    return any(
        _names_a_record(value) or held and any(fnmatchcase(k, value) for k in _KNOWN_NAMES)
        if test in ("-name", "-iname", "-filter")
        else test in ("-path", "-ipath", "-wholename") and _holds_records(_path(folder, value))
        for test, value in zip(map(str.lower, args), args[1:], strict=False)
    )


def _takes_them_along(name: str, args: Sequence[str], folder: str, listed: bool) -> bool:
    """Deleting or moving a folder with the app's records in it, or what a list names."""
    moves = name in ("mv", "move-item")
    if listed and (_deletes_what_is_listed(name, args) or moves and any(map(_is_unnamed, args))):
        return True
    if moves:
        gone = args if _names_its_target(name, args) else args[:-1]
    elif name == "find":
        return "-delete" in args and _names_records(name, args, folder)
    else:
        gone = _emptied(name, args)
    return any(a[:1] != "-" and _holds_records(_path(folder, a), above=True) for a in gone)


#: Programs that unpack an archive.
_UNPACKERS: Final[frozenset[str]] = frozenset(
    "tar bsdtar gtar unzip cpio 7z 7za 7zz expand-archive".split()
)
_TARS: Final[tuple[str, ...]] = ("tar", "bsdtar", "gtar")
#: What tells a program to put whole folders into one, and the option that names it.
_FILLERS: Final[dict[str, tuple[str, str]]] = {
    **dict.fromkeys(_TARS, (r"-?[A-Za-z]*x[A-Za-z]*|--extract|--get", r"-\w*C|--directory")),
    "unzip": (r"[^-].*", r"-\w*d"),
    "cpio": (r"-\w*i\w*|--extract", r"-\w*D|--directory"),
    **dict.fromkeys(("7z", "7za", "7zz"), ("[ex]", "-o")),
    "expand-archive": (".*", "(?i:-destinationpath)"),
    "patch": (".*", "-d|--directory"),
    **{
        name: (r"-\w*[aRr]\w*|--(?:archive|recursive)", "(?!)" if name == "rsync" else _TARGET)
        for name in _COPIERS
    },
}
#: What changes the files of a checkout.
_GIT_FILLS: Final[frozenset[str]] = frozenset(
    "am apply checkout checkout-index cherry-pick clean merge pull read-tree rebase reset "
    "restore revert stash switch".split()
)


def _filled(name: str, args: Sequence[str]) -> list[str]:
    """The folder a call puts whole folders into (``tar x``, ``unzip``, ``cp -r``, ``patch``,
    ``git checkout``), ``.`` where it names none."""
    if name == "git":
        return _filled_by_git(args)
    if name in ("robocopy", "xcopy", "ditto"):  # all that is in the first folder
        return [a for a in args if not re.match(r"-|/[A-Za-z]+(?::|$)", a)][1:2]
    does, into = _FILLERS.get(name, ("", ""))
    told = [*(args[:1] or [""]), *(a for a in args if a[:1] == "-" or name == "unzip")]
    if not does or not any(re.fullmatch(does, a) for a in told):
        return []
    args = _apart(args)
    named = [to for option, to in zip(args, args[1:], strict=False) if re.fullmatch(into, option)]
    return named or ([args[-1]] if name in _COPIERS else ["."])


def _filled_by_git(args: Sequence[str]) -> list[str]:
    sub, *rest = _git_call(args) or [""]
    if sub == "clone":
        into = [a for a in rest if a[:1] != "-"][1:][-1:]
        return [] if any(re.search(r"://|\w@|\.git/?$", a) for a in into) else into
    if sub not in _GIT_FILLS or sub == "stash" and rest[:1] in (["list"], ["show"]):
        return []
    trees = re.findall(r"--work-tree[= ](\S+)", " ".join(args))
    return trees or [_where_git_works(args, "") or "."]


def _is_the_data_folder(path: str) -> bool:
    from dodaios.core.config import DATA_DIR

    return os.path.isabs(path) and _parts(path) == _parts(str(DATA_DIR))


def _changes_records(
    name: str, words: Sequence[str], folder: str, listed: Set[str], went: bool = False
) -> bool:
    """Reading them is free; whatever else is done to them is the person's. ``went``: the line
    itself went to ``folder``."""
    args: Sequence[str] = without_output(words)
    if any(_is_written_there(word, folder, listed) for word in written(words)) or (
        _takes_them_along(name, args, folder, "safety_records" in listed)
    ):
        return True
    if _lands_on_settings(name, args, folder, went) or any(
        _is_the_data_folder(_path(folder, filled)) for filled in _filled(name, args)
    ):
        return True
    if name == "sqlite3":
        named = "safety_records" in listed or any(
            is_a_record(w, folder) or _names_a_record(w) for w in args
        )
        return named and not _only_queries(args)
    if _leaves_files_alone(name, words, args):
        return False
    if "a_record" in listed and any(map(_is_unnamed, args)):
        return True
    folder = _where_git_works(args, folder) if name == "git" else folder
    if name in _COPIERS - {"mv"} and not _names_its_target(name, args):
        args = without_redirects(words)[-1:]  # copying one somewhere changes nothing
    return any(_hands_on_a_record(name, word, folder) for word in args)


def _is_written_there(word: str, folder: str, listed: Set[str]) -> bool:
    """A record by its name, or ``for f in $(ls CONFIG); do echo x > CONFIG/$f; done``."""
    return is_a_record(word, folder) or (
        "a_record" in listed
        and _is_unnamed(word) is not None
        and bool(_settings_in(posixpath.dirname(_path(folder, word))))
    )


def _leaves_files_alone(name: str, words: Sequence[str], args: Sequence[str]) -> bool:
    """Reading a file it is given, whatever else the program can do."""
    if name in ("sed", "awk"):
        return not any(re.match(r"-\w*i|--in-place|inplace", a) for a in args)
    if name == "git":
        return "".join(_git_call(args)[:1]) in _GIT_LOOKS
    return name in ("jq", "find", "diff", *_GREPS) or _classify_call(words)[0] == READ


def _hands_on_a_record(name: str, word: str, folder: str) -> bool:
    if name == "dd":
        return word[:3] == "of=" and is_a_record(word[3:], folder)
    pieces = _pieces(name, word)
    if any(is_a_record(p, folder) for p in (*pieces, *_apart([word])[1:])):
        return True
    if not _runs_code(name):
        return False
    if any(_puts_together(pieces, own[-2:]) for own, below in _agent_places() if not below):
        return True
    # ``Path("data") / "trust" / "audit.db"``
    return re.search(r"\b(?:trust|safety)\b", word) is not None and _names_a_record(word)


def _puts_together(code: Sequence[str], path: Sequence[str]) -> bool:
    """``Path.home() / ".claude" / "settings.json"``: ``code`` as :func:`_pieces` gives it. A
    path that stands there whole was judged as one, unless a home folder is put in front."""
    at_home = re.search(r"(?i)\bhome\b|homedir|expanduser|userprofile", code[0]) is not None
    parts = " ".join(
        piece for piece in code[1:]
        if not all(name in piece for name in path) or at_home and not piece.startswith(home())
    )
    return all(name in parts for name in path)


def changes_a_record(path: str) -> bool:
    """Whether writing, moving or removing ``path``, a file or a folder, changes such a file."""
    path = path.replace("\\", "/")
    plain = _path("", path)
    return (
        is_a_record(path, "") or _holds_records(plain, above=True) or _is_a_second_name(plain)
    )


def _is_a_second_name(path: str) -> bool:
    """A hard link to a settings file: the same file, and no name says so."""
    try:
        here = os.stat(path)
        if here.st_nlink < 2:
            return False
        from dodaios.agent_own_mode import persons_settings

        files = [at for at in persons_settings()[0] if at.exists()]
        return any(os.path.samestat(here, os.stat(at)) for at in files)
    except OSError:  # not there: a new file has one name
        return False


def holds_a_record(folder: str) -> bool:
    """Whether one of them lies in this very folder, or the settings of a coding agent anywhere
    below it (the home folder). The app's own do not count further down, nor its settings file
    here: they lie in the folder of a project the person works on when the app runs from its
    source."""
    return _holds_records(_path("", f"{folder}/*")) or _holds_agent_settings(
        _path("", folder), above=True
    )


def _only_queries(args: Sequence[str]) -> bool:
    """``sqlite3 -readonly file ...`` and ``sqlite3 file "select ..."``."""
    statements = args[1:]
    return "-readonly" in args or bool(statements) and all(map(_SQL_READ.fullmatch, statements))


def _names_a_record(text: str) -> bool:
    """A name nothing else has, in a text or as a pattern: ``audit.db``, ``stop_holds*``."""
    known = [name for name in _KNOWN_NAMES if name not in ("rules.json", "recipients.json")]
    return any(k in text for k in known) or (
        3 < len(re.sub(r"\W", "", text)) < 40 and any(fnmatchcase(k, text) for k in known)
    )


# -------------------------------------------------------------------- the line


def _names_what_it_keeps(args: Sequence[str]) -> bool:
    """``grep tmp`` between a list and a deletion, not ``grep -v tmp``, ``grep .`` or
    ``grep -q keep || rm``."""
    told = [a for a in args if a[:1] != "-"]
    turned_round = any(re.match(r"-\w*[vq]|--invert|--quiet|/v", a) for a in args)
    return (
        len(told) == 1
        and not turned_round
        and re.search(r"\w\w", re.sub(r"\[[^\]]*\]|\\\w", "", told[0])) is not None
    )


def _named_for_others(name: str, args: Sequence[str], folder: str) -> set[str]:
    """What a program that only lists or prints hands to the others of its line."""
    named: set[str] = set()
    if _lists_everything(name, args, folder):
        named.add("disk_wipe")
    if name in _LISTERS:
        if any(_is_private_key(seen_from(folder, a)) for a in _looks_in(name, args)):
            named |= {"private_keys", "files"} if name in _CMDLET_LISTERS else {"private_keys"}
        if any(map(_names_a_record, args)) or _names_records(name, args, folder):
            named.add("safety_records")
        if any(is_a_record(a, folder) for a in _looks_in(name, args)):
            named |= {"safety_records", "a_record"}
    if _lists_settings(name, args, folder):
        named |= {"safety_records", "a_record"}
    return named


class CommandLine:
    """The calls of one line, in order."""

    def __init__(self, folder: str = "") -> None:
        #: Where the line starts, and where it stands.
        self._start = self._folder = folder
        self._previous = UNKNOWN
        self._pushed: list[tuple[str, str]] = []
        #: The same for each shell around this one: its end brings that back.
        self._around: list[tuple[str, str, list[tuple[str, str]]]] = []
        #: The kinds of thing the newest list names.
        self._listed: set[str] = set()
        #: The key files this pipe names, those of the one before (``cat $(ls -A)``), and
        #: what a ``while read`` took from it.
        self._files: list[str] = []
        self._before: list[str] = []
        self._looped: list[str] = []

    def judge(self, call: Call, after: Call | None = None) -> set[str]:
        """The kinds of thing this call touches; ``after`` is the call behind it."""
        if call[0] is ENTER:
            self._around.append((self._folder, self._previous, list(self._pushed)))
            return set()
        if call[0] is LEAVE:
            self._folder, self._previous, self._pushed = self._around.pop()
            return set()
        plain = _tokens(without_redirects(call))[0]
        name = _normalize_word(call[0])
        if name not in MOVERS and _tokens(call)[0] == list(call):
            self._start_a_pipe(call, name)
        if name in _CARRIERS or _tokens(call)[0] != list(call):
            # ``sudo ls``: what it runs is a call of its own. ``exec 3> file``: the shell writes.
            found = _touched_by_wrappers(call, plain, after)
            return found | (set() if plain or not written(call) else self._always_asks(call, ">"))
        found = self._always_asks(call, name)
        if not (call.misread or name[:1] == "-"):
            found |= self._hard_limits(call, name, after)
        self._hand_on(name, without_output(call))
        if name in MOVERS:
            self._go(name, without_output(call))
        return found

    def _always_asks(self, call: Call, name: str) -> set[str]:
        """What asks each time, whatever was allowed before (in Bypass nothing asks)."""
        folder, listed = self._folder, self._listed
        # ``cd $X && rm -rf *``: nobody knows whether that left the folder of the chat.
        places = [folder] if self._is_known(folder) else [folder, self._start]
        args, emptied = without_output(call), "disk_wipe" in listed
        touched = {
            "disk_wipe": any(_deletes_everything(name, args, p, emptied) for p in places),
            uses_a_disk(name, call): True,
            "private_keys": _reads_a_private_key(
                call, folder, "private_keys" in listed, "files" in listed
            ) or any(_hands_on_a_sign_in(call, p) for p in places),
            "safety_records": any(
                _changes_records(name, call, p, listed, _path("", p) != _path("", self._start))
                for p in places
            ),
            "app_control": drives_the_app(call),
        }
        return {kind for kind, touches in touched.items() if kind and touches}

    def _hard_limits(self, call: Call, name: str, after: Call | None) -> set[str]:
        """Money, stored keys and deleting for good (``trust.hard_limits``)."""
        args = without_redirects(call)[1:]
        texts = [text for before, text in zip(call, call[1:], strict=False) if before == "<<<"]
        texts += [call.fed] if call.fed else []
        handed: list[str] = []
        if any(map(_is_unnamed, args)):
            handed = self._looped + (self._files if call.piped else self._before)
        touched = {
            "money": _pays(name, args),
            "permanent_delete": _deletes_for_good(
                name, [*args, *texts] if name in (*_SQL_CLIENTS, "mongosh", "mongo") else args
            ),
            "credentials": _shows_a_key(name, call, after)
            or _reads_a_stored_key(call, self._folder, handed, texts),
        }
        return {kind for kind, touches in touched.items() if touches}

    @staticmethod
    def _is_known(folder: str) -> bool:
        return "$" not in _HOME.sub("", folder)

    def _go(self, name: str, args: Sequence[str]) -> None:
        here = self._folder, self._previous
        if name in ("popd", "pop-location"):
            self._folder, self._previous = self._pushed.pop() if self._pushed else here
            return
        if name in ("pushd", "push-location"):
            self._pushed.append(here)
        to = args[-1] if args else "~"
        self._folder = self._previous if to == "-" else seen_from(self._folder, to)
        self._previous = here[0]

    def _start_a_pipe(self, call: Call, name: str) -> None:
        """What ``$(...)`` stands for in a call is what the pipe just before it named."""
        if not call.piped:
            self._before = self._files
            # ``x=$(ls -A)`` and ``sh -c "cat $(ls -A)"`` hand it on.
            self._files = [*self._before] if any(UNKNOWN in word for word in call) else []
        if name == "read":
            self._looped += self._files

    def _hand_on(self, name: str, args: Sequence[str]) -> None:
        """The newest list is the one the others work on. ``grep tmp`` picks from it."""
        if name in _SOURCES and any(a[:1] != "-" for a in args) and not any(map(_is_unnamed, args)):
            self._listed = set()
        elif name in _FILTERS and _names_what_it_keeps(args):
            self._listed.discard("disk_wipe")
        self._listed |= _named_for_others(name, args, self._folder)
        self._files += _key_files_named(name, args)


def _touched_by_wrappers(call: Call, inner: Sequence[str], after: Call | None) -> set[str]:
    """What the programs in front of another one do themselves."""
    if call.misread:
        return set()
    names = {_normalize_word(word) for word in call[: len(call) - len(inner)]}
    found: set[str] = set()
    if not inner and "env" in names and not _picks_a_harmless_part("", after):
        found.add("credentials")  # nothing to run: it prints the environment
    if {"xargs", "parallel"} & names:
        if inner and _deletes_what_it_is_given(_normalize_word(inner[0]), inner[1:]):
            found.add("permanent_delete")
        if any(a == "-a" and names_a_key_file(b) for a, b in zip(call, call[1:], strict=False)):
            found.add("credentials")
    return found


def _in_containers(name: str, args: Sequence[str]) -> list[str]:
    """The command lines a program was given to run in another system."""
    if name not in _CONTAINERS:
        return []
    starts = [i for i, a in enumerate(args) if _normalize_word(a) in _CARRIED][:4]
    lines = [
        a
        for before, a in zip(["", *args], args, strict=False)
        if re.search(r"\s", a) or re.fullmatch(r"-[a-z]*c", before)
    ]
    return lines + [" ".join(_quoted(args[i:])) for i in starts]


def command_limits(command: str, folder: str = "") -> frozenset[str]:
    """What one line touches. ``folder`` is where it starts, ``""`` where nobody knows.

    The hard limits ``money``, ``credentials`` and ``permanent_delete``; and what else no
    rule covers: ``disk_wipe``, ``disk_access``, ``private_keys``, ``safety_records``,
    ``app_control`` and ``unreadable`` for a line nested too deeply to be read. A line with
    ``persons_alone`` never runs (``app_calls``).
    """
    from dodaios.core.config import DATA_DIR, resolve_config_path
    from dodaios.credential_broker.vault_guard import kept_secrets

    command = str(command or "")
    # One call is judged several times: by the tier, by whoever may answer it, by the card.
    # Not so one that names a route: the person may have blocked it since.
    judged = _judged.__wrapped__ if "api/" in command.lower() else _judged
    settings, secrets = _agent_setting_places(), kept_secrets()
    token, kept = _agent_settings.set(settings), _kept_secrets.set(secrets)
    try:
        return judged(
            command, folder, home(), str(DATA_DIR), str(resolve_config_path()), settings, secrets
        )
    finally:
        _agent_settings.reset(token)
        _kept_secrets.reset(kept)


@lru_cache(maxsize=128)
def _judged(command: str, folder: str, *_places: object) -> frozenset[str]:
    """:func:`command_limits`, remembered as long as the home and the data folder, the
    settings files and the files of stored keys stay."""
    return frozenset(_limits(command, folder, [_MAX_NESTED], set()))


def _limits(command: str, folder: str, left: list[int], seen: set[str]) -> set[str]:
    """``left`` is how much nested text may still be read; ``seen`` holds what was."""
    command = _DRIVE_PATH.sub(lambda path: path.group().replace("\\", "/"), command)
    calls = list(program_calls(_LOADED.sub(r"\1 LOADED=1", command)))
    line = CommandLine(folder)
    found = reaches_the_app(calls)
    for call, after in zip_longest(calls, calls[1:]):
        if call[0] == UNREAD:
            found |= _UNREADABLE
        found |= line.judge(call, after)
        name = _normalize_word(call[0])
        for nested in _in_containers(name, call[1:]):
            if nested in seen:
                continue
            seen.add(nested)
            left[0] -= len(nested)
            if left[0] < 0:
                return found | _UNREADABLE
            found |= _limits(nested, "", left, seen) & (_ELSEWHERE_TOO | _UNREADABLE)
    if "disk_wipe" in found:
        found.add("permanent_delete")
    if "private_keys" in found:
        found.add("credentials")
    return found


def shows_nothing(name: str) -> bool:
    """Whether a program prints none of the files it is given."""
    return name in _BLIND


__all__ = [
    "changes_a_record",
    "command_limits",
    "deletes_in_sql",
    "holds_a_record",
    "home",
    "is_a_record",
    "is_a_text",
    "names_a_key_file",
    "process_folder",
    "publishes",
    "seen_from",
    "shows_nothing",
]
