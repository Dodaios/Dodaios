"""The actions that ask each time, whatever rule or whitelist says.

Four kinds, each a code the card and the Trust page can name:

``money``             paying, buying, transferring, trading.
``credentials``       a call that carries or reveals a password, key or token.
``permanent_delete``  deleting for good: no trash, no undo.
``new_recipient``     sending in the person's name to someone they never wrote
                      to from here before (``recipients.KnownRecipients``).

:func:`hard_limit_for` reads the tool's name, its one-word action and its
arguments. It never decides whether a call runs; it only says that *a person*
must decide, so every place that could answer for the person (a standing
rule, the whitelist, an unattended bridge) checks it first and steps aside.
The one exception is Bypass, of a chat or of the app: it is the person's own
word that nothing asks (docs/risky-actions.md, ``safety.bypass``). What ran
there is recorded with its limit.

Pattern-based on purpose: the limits must hold without a model and without a
network, and the model that proposes the call must not be able to talk its way
around them with a differently named argument. So everything is compared in one
normal form (``deleteMessage``, ``delete-message`` and ``delete_message`` are
the words *delete message*), arguments are read at every depth, and the tool's
name and each action argument are judged on their own: one more argument can add
a limit, never remove one.
"""

from __future__ import annotations

import base64
import binascii
import posixpath
import re
import shlex
import uuid
from collections.abc import Callable, Iterable
from functools import lru_cache
from typing import Any, Final

from dodaios.core.mcp_names import is_tools_server
from dodaios.safety.command_limits import command_limits, deletes_in_sql, names_a_key_file

from .recipients import normalize_recipient

HARD_LIMITS: Final[tuple[str, ...]] = (
    "money",
    "credentials",
    "permanent_delete",
    "new_recipient",
)
#: The limits for which no standing rule may even be saved. ``new_recipient``
#: is different: "always allow sending with Gmail" is a fine rule, it simply
#: never covers the FIRST mail to someone — that one asks whatever is stored.
NO_RULE_LIMITS: Final[frozenset[str]] = frozenset({"money", "credentials", "permanent_delete"})

#: A name that starts with one of these and changes nothing further on is a read.
_READ_VERBS: Final[frozenset[str]] = frozenset(
    "list get read search find fetch retrieve show view describe count check lookup query "
    "browse preview download history status suggest".split()
)
_WRITE_VERBS: Final[frozenset[str]] = frozenset(
    "create add make new update edit set modify delete remove send submit place execute start "
    "cancel confirm approve insert upsert write replace schedule".split()
)
#: Also verbs, but often a noun behind a reading one: ``list refunds``, ``get post``.
_ACTING_VERBS: Final[frozenset[str]] = frozenset(
    "post publish share tweet reply forward invite pay buy purchase sell refund donate transfer "
    "charge withdraw deposit wire trade order purge destroy wipe erase drop".split()
)

_MONEY_VERBS: Final[frozenset[str]] = frozenset(
    {
        "pay",
        "pay_invoice",
        "purchase",
        "buy",
        "sell",
        "order",
        "checkout",
        "transfer",
        "transfer_money",
        "send_money",
        "wire",
        "trade",
        "place_order",
        "charge",
        "refund",
        "withdraw",
        "deposit",
        "tip",
        "donate",
        "subscribe",
        "top_up",
    }
)
#: The same inside a longer name (``buy_now``, ``pay_order``, ``transferMoney``).
_MONEY_WORDS: Final[re.Pattern[str]] = re.compile(
    r"\b(?:pay|buy|purchase|sell|refund|donate|payout|liquidate|top ?up)\b|^(?:charge|tip)\b"
    r"|\b(?:transfer|send|wire|withdraw|deposit|move|swap)\b.*"
    r"\b(?:money|funds?|balance|payment|cash|crypto|coins?|tokens|bitcoin|btc|eth|usdc)\b"
    r"|\b(?:place|submit|create|make|execute|open|complete|confirm|finalize)\b.*"
    r"(?<!work )(?<!sort )\b(?:order|trade|bid)\b(?! lists?\b)"
    r"|\b(?:send|sign|submit|broadcast)\b.*\btransactions?\b"
    r"|\b(?:open|close) (?:all )?positions?\b"
    r"|\b(?:renew|upgrade)\b.*\b(?:subscriptions?|plan|membership)\b"
    r"|\b(?:register|renew)\b.*\bdomains?\b"
    r"|\b(?:book|reserve)\b.*\b(?:flight|hotel|ticket|train|car|ride|trip|cruise)s?\b"
    r"|\b(?:create|make|initiate|schedule|execute|start|submit)\b.*\btransfer\b"
)
#: What costs something when a sum, an account or a plan is named beside it. One more
#: argument can only add the limit.
_MONEY_WITH: Final[tuple[tuple[re.Pattern[str], re.Pattern[str]], ...]] = (
    (
        re.compile(r"\b(?:send|swap|stake|bridge|transfer|subscription|booking)\b"),
        re.compile(r"(?:^|_)amount(?:_|$)"),
    ),
    (
        re.compile(r"\b(?:transfer|subscription|booking)\b"),
        re.compile(r"(?:^|_)(?:price|iban|beneficiary)(?:_|$)"),
    ),
    (
        re.compile(r"\b(?:create|start|change|update) subscription\b"),
        re.compile(r"(?:^|_)(?:plan|product|customer|payment|billing|tier|seats)(?:_|$)"),
    ),
)
#: What else is transferred: ``create_data_transfer``, ``transfer_playback``.
_OTHER_TRANSFER: Final[re.Pattern[str]] = re.compile(
    r"\btransfer\b.*\b(?:owner|ownership|playback|learning|call|chat|conversation|session|issue"
    r"|project|repo|repository|domain|ticket|config|job|runs?)\b"
    r"|\btransfer (?:\w+ )?(?:files?|data|objects?)\b|\b(?:file|data|storage|object) transfer\b"
)
_MONEY_TOOLS: Final[re.Pattern[str]] = re.compile(
    r"(?i)(stripe|paypal|wise|revolut|bank|wallet|coinbase|binance|kraken|broker|trading|"
    r"payment|checkout|invoice|billing)"
)
#: A server is a payment service by a whole word of its name: a ``mqtt broker`` is none.
_MONEY_SERVERS: Final[re.Pattern[str]] = re.compile(
    r"\b(?:stripe|paypal|wise|revolut|bank|banking|coinbase|binance|kraken|trading|payments?|checkout"
    r"|invoices?|invoicing|billing)\b"
)
#: What a payment service also keeps, and what costs nobody anything to write.
_NO_MONEY: Final[re.Pattern[str]] = re.compile(
    r"\b(?:customer|product|price|coupon|webhook|feedback|note|statement|report|receipt|categor(?:y|ie))s?$"
)
_MONEY_COMMAND: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b(stripe|paypal)\b[^\n]*\b(charge|pay|payout|transfer|refund)s?\b"
)

#: Argument names that carry a credential. Exact names, not substrings:
#: ``page_token`` and ``session_key`` are plumbing, not secrets.
_CREDENTIAL_KEYS: Final[frozenset[str]] = frozenset(
    {
        "password",
        "passwd",
        "passphrase",
        "new_password",
        "old_password",
        "current_password",
        "secret",
        "client_secret",
        "api_key",
        "apikey",
        "api_token",
        "access_token",
        "refresh_token",
        "bearer_token",
        "auth_token",
        "private_key",
        "credential",
        "credentials",
        "otp",
        "one_time_code",
        "pin",
        "pin_code",
        "recovery_code",
    }
)
#: The same behind another word: ``smtp_password``, ``aws_secret_access_key``.
_CREDENTIAL_SUFFIX: Final[re.Pattern[str]] = re.compile(
    r"_(?:password|passwd|passphrase|secret|credentials?"
    r"|(?:api|access|refresh|bearer|auth)_token|(?:api|private|secret|access)_key)$"
)
_CREDENTIAL_VERBS: Final[frozenset[str]] = frozenset(
    {
        "reveal_secret",
        "reveal_password",
        "show_password",
        "export_credentials",
        "export_secrets",
        "change_password",
        "reset_password",
        "set_password",
        "rotate_key",
        "rotate_secret",
        "create_token",
        "create_api_key",
        "read_secret",
        "get_secret",
    }
)
_CREDENTIAL_COMMAND: Final[re.Pattern[str]] = re.compile(
    r"(?i)(\bkeyring\b|\bssh-keygen\b|authorized_keys|\bid_(rsa|ed25519)\b|\bcmdkey\b"
    r"|security\s+(?:find-(?:generic|internet)-password|dump-keychain)|\bsecret-tool\b|\bpass\s+(show|insert)\b"
    r"|\bgh\s+auth\s+token\b|\baws\s+configure\b|\bgcloud\s+auth\s+print-access-token\b"
    r"|(?:^|[;&|\"']|echo|Write-\w+)\s*\(?\[(?:System\.)?Environment\]::GetEnvironmentVariable"
    r"\(\s*[\"']\w*(?:KEY|TOKEN|SECRET|PASSWORD)"
    r"|\b(export|set|\$env:)\s*[A-Z0-9_]*(KEY|TOKEN|SECRET|PASSWORD|PASSWD)\s*=)"
)

_DELETE_VERBS: Final[frozenset[str]] = frozenset(
    {
        "delete_message",
        "delete_file",
        "delete_permanently",
        "permanently_delete",
        "purge",
        "destroy",
        "wipe",
        "shred",
        "delete_repository",
        "delete_repo",
        "delete_database",
        "delete_table",
        "drop_table",
        "drop_database",
        "empty_trash",
        "delete_account",
        "delete_project",
    }
)
_DELETE_TOOL_NAMES: Final[frozenset[str]] = _DELETE_VERBS - {"delete_file"}
#: A connected server says nothing about a trash, so its deletes count as final,
#: but for things nobody loses.
_SERVER_DELETE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:delete|purge|destroy|wipe|erase|shred|flush ?(?:all|db))\b"
    r"|\bremove (?:objects?|files?|buckets?|databases?|tables?|repository)\b"
    r"|\bdrop (?:table|database|schema|collection|index|column)\b"
)
_NOT_LOST: Final[re.Pattern[str]] = re.compile(
    r"\b(?:events?|labels?|tags?|drafts?|reactions?|reminders?|cache|notifications?"
    # Part of a document: an edit, not a deletion.
    r"|lines?|ranges?|cells?|paragraphs?|slides?|text|selection)\b"
)
_SEARCH: Final[re.Pattern[str]] = re.compile(r"\b(?:search|find|lookup|web)\b")
_SQL_KEY: Final[re.Pattern[str]] = re.compile(r"(?:^|_)(?:sql|query|queries|statements?)$")
_SPEAKS_SQL: Final[re.Pattern[str]] = re.compile(
    r"\b(?:\w*sql\w*|pg|db|databases?|postgres|supabase|neon|bigquery|snowflake|redshift"
    r"|clickhouse|duckdb|execute|migrations?)\b"
)
#: For a tool that does not speak SQL and may just look the words up: nothing but the statement.
_ONLY_SQL: Final[re.Pattern[str]] = re.compile(
    r"(?is)\s*(?:drop\s+(?:table|database|schema)|truncate\s+table)\s+(?:if\s+exists\s+)?"
    r"[\w.\"`-]+(?:\s+(?:cascade|restrict))?\s*(?:[;,].*)?"
)
_DELETE_COMMAND: Final[re.Pattern[str]] = re.compile(
    r"(?i)(\brm\s+(-[a-z]*\s+)*-[a-z]*[rf][a-z]*\b|\bdel\s+(/[a-z]\s+)*/[sfq]\b|\brd\s+/s\b|\brmdir\s+/s\b"
    r"|remove-item\b[^\n]*-recurse|\bshred\b|\bmkfs\b|\bformat\s+[a-z]:|\bdiskpart\b"
    r"|\bdrop\s+(table|database|schema)\b|\btruncate\s+table\b"
    r"|\bgit\s+push\b[^\n]*\s(-f|--force)\b|\bgit\s+branch\s+-D\b|\bgit\s+reset\s+--hard\b"
    r"|\bgit\s+clean\s+-[a-z]*f|\bgh\s+repo\s+delete\b)"
)

_OUTBOUND_VERBS: Final[re.Pattern[str]] = re.compile(
    r"(?i)^(send|send_message|send_mail|send_email|send_sms|send_dm|reply|reply_message|reply_mail"
    r"|forward|forward_message|post|post_message|create_post|publish|tweet|share|share_file"
    r"|share_item|invite|message|email|comment|create_comment|create_draft_and_send|dm"
    r"|place_call)$"
)
#: A name that starts by saying so (``send_email``) ...
_PLAIN_SEND: Final[re.Pattern[str]] = re.compile(
    r"^(?:send|post|publish|share|tweet|reply|forward)\b"
)
#: ... or says it further on (``slack_post_message``, ``gmail_send_email``).
_OUTBOUND_WORDS: Final[re.Pattern[str]] = re.compile(
    r"\b(?:send|publish|tweet|invite|reply|broadcast|grant)\b|^(?:post|share|forward)\b"
    r"|\b(?:post|share|forward) (?:\w+ )?(?:message|mail|email|file|item|link)\b|\bcreate post\b"
    r"|\b(?:create|schedule|compose)\b.*\b(?:message|mail|email|sms|dm|tweet|post)$"
    r"|\b(?:create|add|insert|update|set|enable)\b.*"
    r"\b(?:permissions?|collaborat(?:or|ion)s?|acl(?: rule)?|forwarding(?: address)?)$"
    r"|\badd\b.*\b(?:(?:member|viewer|editor|participant|guest|attendee|delegate)s?$|sharing\b)"
    r"|\b(?:permissions?|collaborators?|members?|acl) (?:create|insert|add|update)$"
    r"|\bcreate\b.*\b(?:shared?|sharing|shareable|public) link\b"
)
_CALL: Final[re.Pattern[str]] = re.compile(
    r"\bcall contact\b|\b(?:place|make|start|create) (?:phone |outbound )?call\b"
    r"|\btelephony outbound\b"
)
_SENDING: Final[frozenset[str]] = frozenset(
    "send reply forward post publish share tweet invite broadcast".split()
)
#: A name led by one of these takes a message back or leaves it unsent.
_UNSENT: Final[frozenset[str]] = frozenset(
    "delete remove cancel revoke unshare archive trash draft".split()
)
#: Such a call goes to somebody; a public post does not, nor does what is sent to a program.
_ADDRESSED: Final[re.Pattern[str]] = re.compile(
    r"\b(?:send|forward|share(?:d|able)?|sharing|invite|reply|message|e?mail|sms|dm|call"
    r"|permissions?|acl|(?:collaborator|member|viewer|editor|participant|guest|attendee|delegate)s?)\b"
)
_TO_A_PROGRAM: Final[re.Pattern[str]] = re.compile(
    r"\b(?:requests?|keys?|keystrokes?|inputs?|commands?|events?|signals?|transactions?)\b"
)
#: Arguments that name the message or thread a reply answers.
_ANSWERED: Final[re.Pattern[str]] = re.compile(
    r"^(?:\w+_)?(?:message|thread|comment|reply|mail|email)_(?:id|ts)$|^(?:id|ts)$"
)
#: Servers whose tools write to this computer only.
_ON_THIS_COMPUTER: Final[re.Pattern[str]] = re.compile(
    r"\b(?:file ?system|files?|fs|shell|terminal|bash|powershell|desktop|commander|serena|editor"
    r"|ide|jetbrains|vscode|jupyter|notebook|obsidian|docker|sqlite|memory|git|local)\b"
)
#: Made to hold a key, or a page the person is signed in to.
_KEEPS_KEYS: Final[re.Pattern[str]] = re.compile(
    r"\b(?:secrets?|credentials?|passwords?|vault|keychain|env|environment|variables?|tokens?"
    r"|browser|playwright|puppeteer|chrome)\b"
)
#: Tools whose "sending" is internal plumbing, not the person's name on a wire.
_INTERNAL_TOOLS: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:^|_|-)(agent|worker|subagent|harness|society|mission|spawn|local_notify|toast_notification)(?:$|_|-)"
)
_RECIPIENT_KEYS: Final[tuple[str, ...]] = (
    "to",
    "cc",
    "bcc",
    "recipient",
    "recipients",
    "recipient_id",
    "recipient_ids",
    "email",
    "emails",
    "phone",
    "phone_number",
    "number",
    "contact",
    "channel",
    "channel_id",
    "chat_id",
    "user_id",
    "username",
    "handle",
    "email_address",
    "email_addresses",
    "to_number",
    "phone_numbers",
    "channels",
    "channel_ids",
    "chat_ids",
    "user_ids",
    "users",
    "members",
    "conversation_id",
    "room_id",
    "jid",
    "receiver",
    "receivers",
    "address",
    "addresses",
    "space",
    "space_id",
    "group",
    "group_id",
    "peer",
    "entity",
    # What a stored draft says, and to whom, only its id tells.
    "draft_id",
)
#: ``toRecipients``, ``to_email``, ``bcc_addresses``.
_RECIPIENT_PREFIXED: Final[re.Pattern[str]] = re.compile(
    r"(?:to|cc|bcc|recipient)_(?:e?mails?|address(?:es)?|numbers?|phones?|recipients?|users?|ids?)"
)
#: Whoever is named here is invited, gets access or gets every later mail, whatever the
#: tool is called.
_INVITED: Final[re.Pattern[str]] = re.compile(
    r"(?!remov|delet)(?:\w+_)?(?:attendee|invitee|guest|grantee|collaborator|participant)s?"
    r"(?:_e?mails?)?"
    r"|share(?:d)?_with(?:_\w+)?|add_(?:e?mails|users|members|people)"
    r"|new_owner(?:_\w+)?|forward(?:ing)?(?:_(?:to|e?mail|address(?:es)?))?"
)
#: For an entry in a calendar an address under these is a guest too.
_WITH: Final[frozenset[str]] = frozenset({"with", "people"})
_AN_ENTRY: Final[re.Pattern[str]] = re.compile(r"\b(?:event|meeting|calendar|appointment)s?\b")
#: What an address looks like inside an object (``{"email": ...}``): every key of
#: one of the first line, else what there is.
_ADDRESS_KEYS: Final[tuple[tuple[str, ...], ...]] = (
    ("email", "address", "email_address", "phone"),
    ("id", "name", "username"),
)
#: Sharing with everybody, however a call says it: never a receiver somebody already knows.
ANYONE: Final[str] = "anyone with the link"
_SHARES: Final[re.Pattern[str]] = re.compile(
    r"\b(?:share(?:d|able)?|sharing|permissions?|access|link|public)\b"
)
#: A tool that does so by its name, unless the call says ``enabled=false``.
_MAKES_PUBLIC: Final[re.Pattern[str]] = re.compile(
    r"\bmake\b.*\bpublic\b|\b(?:set|enable|turn on)\b.*\blink sharing\b"
)
_EVERYBODY: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:anyone|everyone|anonymous)(?:[ _-]?with[ _-]?(?:the[ _-]?)?link)?"
)
#: Arguments that say who may open a thing, and what they say when everybody may.
_OPEN_TO: Final[re.Pattern[str]] = re.compile(
    r"(?:^|_)(?:visibility|audience|access|privacy|scope)(?:_(?:mode|level|type))?$"
)
#: Tools that show a file, and the arguments that name it.
_SHOWS_A_FILE: Final[re.Pattern[str]] = re.compile(
    r"^(?:read|view|cat|grep)$|\b(?:read|get|view|cat|download)\b.*\bfiles?\b"
)
_NAMES_A_FILE: Final[re.Pattern[str]] = re.compile(r"(?:^|_)(?:paths?|files?|file_?name)$")
#: The text of a message, who it is from and what it answers: none names a recipient.
_NOT_ADDRESSED: Final[frozenset[str]] = frozenset(
    "blocks attachments embeds from sender reply_to author committer in_reply_to references".split()
)
#: Under such a name an unknown service may say who a message is for.
_MAYBE_WHO: Final[re.Pattern[str]] = re.compile(
    r"(?:^|_)(?:user|users|username|member|participant|person|people|profile|friend|follower"
    r"|contact|target|dest|destination|urn|login|nick|nickname|who|whom|peer|partner|customer"
    r"|client|lead|candidate|team|room|chat|group|conversation|device|page|account|workspace"
    r"|space|audience|segment|list|domain|guild|topic|webhook|recipient|receiver|addressee|screen|phone|mobile|address|e?mail)"
    r"(?:_(?:id|ids|name|names|urn|handle|slug|key|url|no|number))?$|^(?:url|name|id)$"
)
#: An address here is most likely the person's own account.
_OWN_ACCOUNT: Final[re.Pattern[str]] = re.compile(
    r"(?:^|_)(?:from|sender|account|user|profile|login|delegate)(?:_|$)"
)
_PHONE: Final[re.Pattern[str]] = re.compile(r"\+\d[\d ()./-]{6,}")
#: A whole mail in one argument, often in base64.
_RAW_MAIL: Final[frozenset[str]] = frozenset({"raw", "mime", "eml", "raw_message"})
#: Where a message goes, whatever the tool is called.
_PLACES: Final[tuple[str, ...]] = ("channel", "chat_id", "recipient", "receiver", "space_id")
_SPOKEN: Final[frozenset[str]] = frozenset(
    "body text message html content caption blocks payload".split()
)

_ACTION_KEYS: Final[tuple[str, ...]] = ("action", "operation", "method", "mode")
_COMMAND_KEYS: Final[frozenset[str]] = frozenset({"command", "cmd"})
#: Other names a tool may take a command line under.
_ALSO_COMMANDS: Final[re.Pattern[str]] = re.compile(
    r"(?:^|_)(?:commands?|cmd|cmdline|command_line|(?:cmd|command)_(?:string|text)|program"
    r"|executable)$"
)
#: Arguments that hold a line only where a shell takes it: a server or a tool of that name,
#: or an argument that names the shell.
_TYPED: Final[frozenset[str]] = frozenset(
    "script input stdin keys text data code line lines".split()
)
_IS_A_SHELL: Final[re.Pattern[str]] = re.compile(
    r"\b(?:shell|bash|zsh|sh|powershell|pwsh|cmd|terminal|tmux|iterm|ssh|commands?"
    r"|commander)\b"
)
_ENCODED: Final[re.Pattern[str]] = re.compile(r"(?:data:[^,]*,)?([A-Za-z0-9+/_\s-]{16,}={0,2})")

#: Argument names a message body travels in, for the outbound check.
BODY_KEYS: Final[tuple[str, ...]] = (
    "body",
    "text",
    "message",
    "content",
    "html",
    "caption",
    "comment",
    "description",
    "subject",
)


def bare_tool(name: str) -> str:
    """``mcp__dodaios__gmail`` or ``gmail/send_mail`` -> bare tool name."""
    text = (name or "").strip()
    if text.startswith("mcp__"):
        text = text.split("__", 2)[-1]
    if "/" in text:
        text = text.rsplit("/", 1)[-1]
    return text


def _words(text: str) -> str:
    """``deleteMessage``, ``delete-message``, ``DELETE_MESSAGE`` -> ``delete message``."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", text)
    return " ".join(re.findall(r"[a-z0-9]+", spaced.lower()))


@lru_cache(maxsize=4096)
def _field_name(key: Any) -> str:
    """``accessToken`` -> ``access_token``; a payload repeats its few names a lot."""
    return _words(str(key)).replace(" ", "_")


#: ``mcp_mail_send_email`` and ``mail.send_email``, as some agents write a connected tool.
#: Behind a dot only a name that says what it does: ``README.md`` is a file.
_OTHER_SPELLING: Final[re.Pattern[str]] = re.compile(
    r"(?i:mcp)_([^_.]+)_(\w+)|([A-Za-z][\w-]*)\.((?:\w+[_-])??(?i:"
    + "|".join(sorted(_READ_VERBS | _WRITE_VERBS | _ACTING_VERBS))
    + r")(?:[A-Z_-][\w-]*)?)"
)


def _split_name(tool_name: str) -> tuple[str, list[str]]:
    """``(server, readings of the tool's name)``; no server for the app's own tools.

    ``mcp__my__srv__send_mail`` does not say where the server's name ends, so
    both ``srv send mail`` and ``send mail`` are read.
    """
    text = re.sub(r"(?i)^mcp__", "", (tool_name or "").strip()).replace("/", "__")
    server, found, tool = text.partition("__")
    if not found and (other := _OTHER_SPELLING.fullmatch(text)):
        server, tool = (part for part in other.groups() if part)
        found = "_"
    if not found:
        server, tool = "", text
    names = list(dict.fromkeys((_words(tool), _words(tool.rpartition("__")[2]))))
    return "" if is_tools_server(server.lower()) else _words(server), names


def fields_of(args: Any, *, skip: Iterable[str] = ()) -> list[tuple[str, Any]]:
    """Every ``(argument name, value)`` at every depth, the outer ones first.

    Names are in normal form (``accessToken`` -> ``access_token``). Nothing is
    read below a name in ``skip``.
    """
    found: list[tuple[str, Any]] = []
    level: list[Any] = [args]
    while level:
        below: list[Any] = []
        for node in level:
            if isinstance(node, dict):
                named = [(_field_name(k), v) for k, v in node.items()]
                found.extend(named)
                below.extend(v for k, v in named if k not in skip)
            elif isinstance(node, (list, tuple)):
                below.extend(node)
        level = [node for node in below if isinstance(node, (dict, list, tuple))]
    return found


def texts_of(value: Any, key: str = "", *, skip: Callable[[str], bool]) -> list[tuple[str, str]]:
    """Every text in ``value`` with the name it stands under, at every depth."""
    found: list[tuple[str, str]] = []
    left: list[tuple[str, Any]] = [(key, value)]
    while left:
        key, node = left.pop()
        if isinstance(node, str):
            found.append((key, node))
        elif isinstance(node, dict):
            found.extend(("", k) for k in node if isinstance(k, str) and len(k) > 19)
            named = [(_field_name(k), v) for k, v in node.items()]
            left.extend(pair for pair in reversed(named) if not skip(pair[0]))
        elif isinstance(node, (list, tuple)):
            left.extend((key, item) for item in reversed(node))
    return found


def decoded_text(text: str) -> str:
    """The text a base64 value holds, ``""`` when it is none; of a binary file its readable runs."""
    encoded = _ENCODED.fullmatch(text.strip())
    if encoded is None:
        return ""
    packed = "".join(encoded[1].split()).replace("-", "+").replace("_", "/").rstrip("=")
    try:
        data = base64.b64decode(packed + "=" * (-len(packed) % 4)).replace(b"\0", b"")
    except (binascii.Error, ValueError):  # not base64 after all
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:  # another character set, or no text file
        return b"\n".join(re.findall(rb"[\t\n\r -~]{16,}", data)).decode("ascii")


def action_of(args: dict[str, Any] | None) -> str:
    """The one-word action of a mixed tool (``gmail``: ``send_message``), else ``""``."""
    for key in _ACTION_KEYS:
        raw = (args or {}).get(key)
        if isinstance(raw, str):
            word = raw.strip().lower()
            if re.fullmatch(r"[a-z][a-z0-9_.-]{0,39}", word):
                return word
    return ""


def _actions(fields: list[tuple[str, Any]]) -> list[str]:
    """What every action argument says, in normal form."""
    return [
        _words(value)
        for key, value in fields
        if key in _ACTION_KEYS and isinstance(value, str) and len(value) <= 80
    ]


def command_of(args: dict[str, Any] | None) -> str:
    """The shell text of a call: every ``command`` argument, one per line."""
    return _command_in(fields_of(args or {}))


def command_lines(tool_name: str, args: dict[str, Any] | None) -> str:
    """:func:`command_of`, also under any other name this tool takes a line in: a bare
    ``argv``, a ``program``, or for a shell the ``script`` and the ``input``."""
    server, names = _split_name(tool_name)
    fields = fields_of(args or {})
    return _command_in(fields, every=True, typed=_is_a_shell(server, names, fields))


def _is_a_shell(server: str, names: list[str], fields: list[tuple[str, Any]]) -> bool:
    shells = [_words(v) for k, v in fields if k in ("interpreter", "shell") and isinstance(v, str)]
    return bool(server) and any(map(_IS_A_SHELL.search, (server, *names, *shells)))


def _command_in(
    fields: list[tuple[str, Any]], *, every: bool = False, typed: bool = False
) -> str:
    """The lines under ``command`` and ``cmd``; with ``every`` under any name that says
    command, or as an ``argv`` of its own, with ``typed`` also what is typed into a shell."""
    lists = [
        (key, value)
        for key, value in fields
        if key in ("args", "argv", "arguments") and value and _all_texts(value)
    ]
    given = [shlex.join(value) if isinstance(value, list) else value for _, value in lists]
    lines = [
        line
        for key, value in fields
        if key in _COMMAND_KEYS
        or (every and _ALSO_COMMANDS.search(key))
        or (typed and key in _TYPED)
        for line in _command_lines(value, given, several=key.endswith("s"))
    ]
    if every and not lines:  # an ``argv`` with the program in it
        lines = [shlex.join(value) for _, value in lists if isinstance(value, list)]
    return "\n".join(dict.fromkeys(line for line in lines if line.strip()))


def _all_texts(value: Any) -> bool:
    parts = value if isinstance(value, list) else [value]
    return all(isinstance(part, str) for part in parts)


def _command_lines(value: Any, given: list[str], *, several: bool) -> list[str]:
    """``value`` as lines; a list is the words of one line, or ``several`` lines."""
    if isinstance(value, str) and value.strip():
        return [f"{value} {rest}" for rest in given] or [value]
    if not isinstance(value, list) or not value:
        return []
    parts = [str(part) for part in value]
    return parts if several or re.search(r"\s", parts[0].strip()) else [shlex.join(parts)]


def reads_only(tool_name: str) -> bool:
    """Whether a tool's name says that it only looks something up (``github/get_issue``)."""
    return _reads_only(_split_name(tool_name)[1][-1])


def may_touch_a_limit(tool_name: str) -> bool:
    """Whether some call of this connected tool could: it does more than read. An agent
    that remembers "always" for it would not ask again."""
    server, names = _split_name(tool_name)
    return bool(server) and not _reads_only(names[-1])


def _reads_only(name: str) -> bool:
    """``list refunds`` reads; ``create refund`` and ``get or create link`` do not."""
    words = name.split()
    verb = next((w for w in words if w in _READ_VERBS | _WRITE_VERBS | _ACTING_VERBS), "")
    # ``preview and post`` does both; in ``get post`` the second one is a noun.
    acts = _WRITE_VERBS | {"publish"} | (_ACTING_VERBS if {"and", "then"} & set(words) else set())
    return verb in _READ_VERBS and not acts & set(words)


# ---------------------------------------------------------------- recipients


def _split_addresses(text: str) -> list[str]:
    """The entries of a list in one text; ``Last, First <address>`` is one of them."""
    found: list[str] = []
    for piece in re.findall(r"(?:\"[^\"]*\"|[^,;\n])+", text):
        piece = piece.strip()
        # A name alone in front of ``name <address>`` is the first half of that entry.
        if found and "<" in piece and not re.search(r"@|\d{5}", found[-1]):
            piece = f"{found.pop()}, {piece}"
        if piece:
            found.append(piece)
    return found


def addresses_in(raw: Any) -> tuple[list[str], bool]:
    """``(what the value names, whether part of it could not be read)``."""
    if isinstance(raw, dict):
        named = {_field_name(k): v for k, v in raw.items()}
        best = next((keys for keys in _ADDRESS_KEYS if named.keys() & set(keys)), ())
        parts = [named[k] for k in best if k in named]
        # A tool that prints the object as text sends to every address in it.
        parts += [text for _, text in texts_of(raw, skip=lambda _k: False) if "@" in text]
        unread = bool(raw) and not parts
    elif isinstance(raw, (list, tuple)):
        parts, unread = list(raw), False
    elif raw is None or isinstance(raw, bool):
        return [], False
    else:
        return _split_addresses(str(raw)), False
    read = [addresses_in(part) for part in parts]
    found = dict.fromkeys(a for part, _ in read for a in part)
    return list(found), unread or any(missed for _, missed in read)


def _only_addresses(text: str) -> list[str]:
    """The entries of a text that is nothing but mail addresses or phone numbers."""
    found = _split_addresses(text) if "@" in text or text.startswith("+") else []
    read = [_PHONE.fullmatch(one) or "@" in normalize_recipient(one).strip("@") for one in found]
    return found if all(read) else []


def _spelled_out(node: Any) -> Any:
    """``{"name": "Bcc", "value": x}`` says ``{"bcc": x}``, and a raw mail names people too."""
    if isinstance(node, (list, tuple)):
        return [_spelled_out(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for key, value in node.items():
        name = _field_name(key)
        label = node.get("name", node.get("key"))
        if name == "value" and isinstance(label, str):
            value = {label: value}
        elif name in _RAW_MAIL and isinstance(value, str):
            head = re.split(r"\r?\n\r?\n", decoded_text(value) or value, maxsplit=1)[0]
            value = [
                {line[1]: line[2]}
                for line in re.finditer(r"(?im)^(to|cc|bcc)[ \t]*:((?:.|\n[ \t])*)", head)
            ]
        out[key] = _spelled_out(value)
    return out


def _answers(names: list[str], fields: list[tuple[str, Any]]) -> bool:
    """A reply that names the message or thread it answers goes to whoever is in there."""
    said = " ".join([*names, *_actions(fields)]).split()
    return bool({"reply", "respond", "answer"} & set(said)) and any(
        _ANSWERED.search(key) and _has_value(value) for key, value in fields
    )


def _recipients(tool_name: str, args: dict[str, Any] | None) -> tuple[list[str], bool]:
    """``(every address the call writes to, whether one is named but unreadable)``."""
    found: list[str] = []
    named = unread = False
    server, names = _split_name(tool_name)
    call = _spelled_out(args or {})
    fields = fields_of(call, skip=_NOT_ADDRESSED)
    for key, value in fields:
        invited = _INVITED.fullmatch(key) is not None
        if not (invited or _names_a_receiver(key) or (key == "name" and "call contact" in names)):
            continue
        inner, missed = addresses_in(value)
        if key == "number" or invited:  # not an issue's number, not a head count
            inner = [v for v in inner if not re.fullmatch(r"\d{1,5}", v)]
        elif key.partition("_")[0] not in ("cc", "bcc"):  # an empty copy field is just empty
            named = named or not (value is None or isinstance(value, bool))
        unread = unread or missed
        found += inner
    if server:
        found = _with_other_addresses(call, found)
    if _is_for_everybody(names, fields):
        return [*found, ANYONE], True
    return list(dict.fromkeys(found)), unread or (named and not (found or _answers(names, fields)))


def _names_a_receiver(key: str) -> bool:
    return key in _RECIPIENT_KEYS or _RECIPIENT_PREFIXED.fullmatch(key) is not None


def _is_for_everybody(names: list[str], fields: list[tuple[str, Any]]) -> bool:
    """``share_file(public=true)``, ``create_permission(type="anyone")``, ``make_public``."""
    said = [*names, *_actions(fields)]
    if not any(map(_SHARES.search, said)):
        return False
    if any(map(_MAKES_PUBLIC.search, said)) and all(value is not False for _, value in fields):
        return True
    return any(
        bool(value)  # as the tool reads it: ``1`` and ``"yes"`` are true
        if key in ("public", "is_public", "make_public")
        else key not in BODY_KEYS
        and isinstance(value, str)
        and (
            _EVERYBODY.fullmatch(value.strip())
            or (_OPEN_TO.search(key) and value.strip().lower() in ("public", "link"))
        )
        for key, value in fields
    )


def _with_other_addresses(call: Any, found: list[str]) -> list[str]:
    """``found`` and the addresses under a name that says nothing here: another service
    may read them. The person's own account counts only when nobody else is named."""
    others: list[str] = []
    own: list[str] = []
    for key, text in texts_of(call, skip=_NOT_ADDRESSED.__contains__):
        if key not in BODY_KEYS and not key.endswith("_id"):
            (own if _OWN_ACCOUNT.search(key) else others).extend(_only_addresses(text))
    return found + others or own


def _somebody(tool_name: str, args: dict[str, Any] | None) -> list[str]:
    """What stands for the receiver when a connected tool's message names nobody: the tool,
    with what the call says under a name that may mean a person or a place.

    So its first message asks, as any first message does, and later ones do not.
    """
    server, names = _split_name(tool_name)
    fields = fields_of(args or {})
    said = [*names, *_actions(fields)]
    if not server or _answers(names, fields) or any(map(_TO_A_PROGRAM.search, said)):
        return []
    if not any(map(_ADDRESSED.search, said)):
        return []
    who = {
        _short_name(str(one).strip())
        for key, value in fields
        if _MAYBE_WHO.search(key)
        for one in (value if isinstance(value, list) else [value])
        if isinstance(one, (str, int)) and _has_value(one)
    }
    return [" ".join([f"{server}/{names[-1]}", *sorted(who)])]


def _short_name(value: str) -> str:
    """``value`` as the ledger keeps it: of a webhook address, a secret, only an id."""
    if len(value) > 60 or "://" in value:
        return uuid.uuid5(uuid.NAMESPACE_URL, value).hex
    return value.replace("@", " at ")


def written_to(tool_name: str, args: dict[str, Any] | None) -> list[str]:
    """What the ledger remembers of a send: its recipients, else the tool."""
    found, unread = _recipients(tool_name, args)
    found = [name for name in found if name != ANYONE]
    return found or ([] if unread else _somebody(tool_name, args))


def recipients_of(tool_name: str, args: dict[str, Any] | None) -> list[str]:
    """Every address, handle or channel the call writes to, in call order."""
    return _recipients(tool_name, args)[0]


def all_known(
    tool_name: str,
    args: dict[str, Any] | None,
    recipients_known: Callable[[Iterable[str]], bool] | None = None,
) -> bool:
    """Whether every recipient was written to before; one nobody can read was not."""
    if _recipients(tool_name, args)[1]:
        return False
    recipients = written_to(tool_name, args)
    if not recipients:
        return True
    if recipients_known is None:
        from .recipients import known_recipients

        recipients_known = known_recipients().knows_all
    return bool(recipients_known(recipients))


def is_outbound(tool_name: str, args: dict[str, Any] | None) -> bool:
    """Whether this call puts something on a wire in the person's name."""
    return bool(send_kind(tool_name, args))


def send_kind(tool_name: str, args: dict[str, Any] | None) -> str:
    """``"plain"`` for a send that is called one (``send_mail``), ``"message"`` for any
    other, ``"invite"`` for an entry that only invites people, ``""`` for no send."""
    if _INTERNAL_TOOLS.search(bare_tool(tool_name).lower()):
        return ""
    fields = fields_of(args or {})
    server, names = _split_name(tool_name)
    actions = _actions(fields)
    said = [name for name in (*names, *actions) if not (_reads_only(name) or _unsent(name))]
    # An app action names its route: POST /api/telephony/outbound rings a phone.
    routes = [_words(str(value)) for key, value in fields if key == "action_id"]
    if (
        any(_OUTBOUND_VERBS.match(action.replace(" ", "_")) for action in actions)
        or any(map(_PLAIN_SEND.search, said))
        or any(map(_CALL.search, [*said, *routes]))
    ):
        return "plain"
    tells = bool(server) and names[-1] in said and _tells_somebody(names[-1], fields)
    if tells or any(map(_OUTBOUND_WORDS.search, said)):
        return "message"
    if said and _is_for_everybody(said, fields):
        return "message"
    entry = _AN_ENTRY.search(" ".join([server, *said])) is not None
    return "invite" if said and _invites(fields, entry) else ""


def _invites(fields: list[tuple[str, Any]], entry: bool) -> bool:
    return any(  # ``guests: 4`` is a head count
        entry and any(map(_only_addresses, addresses_in(value)[0]))
        if key in _WITH
        else _INVITED.fullmatch(key) and any(not one.isdigit() for one in addresses_in(value)[0])
        for key, value in fields
    )


def _unsent(name: str) -> bool:
    """``cancel invite`` and ``create draft reply`` send nothing; ``forward and archive`` does."""
    words = name.split()
    if _SENDING & set(words) and {"and", "then"} & set(words):
        return False
    first = next((w for w in words if w in _UNSENT | _SENDING | _WRITE_VERBS), "")
    return first in _UNSENT or ("draft" in words and first not in _SENDING)


def _tells_somebody(name: str, fields: list[tuple[str, Any]]) -> bool:
    """A text beside an address, or in a tool called ``dm``, says what the name does not."""
    if not any(key in _SPOKEN and _has_value(value) for key, value in fields):
        return False
    return name in ("dm", "message") or any(
        _has_value(value)
        if key.startswith(_PLACES)
        else (key == "to" or _RECIPIENT_PREFIXED.fullmatch(key))
        and any(map(_only_addresses, addresses_in(value)[0]))
        for key, value in fields
    )


def handed_over(tool_name: str) -> str:
    """Where a connected tool puts the text of a call: ``"service"`` for one that others
    may read, ``"read"`` for what it only looks up there, ``"kept"`` for a place made for
    keys or not sent on, ``""`` for this computer."""
    server, names = _split_name(tool_name)
    if not server or _ON_THIS_COMPUTER.search(server):
        return ""
    kept = _KEEPS_KEYS.search(f"{server} {names[-1]}")
    if _reads_only(names[-1]):
        return "" if kept else "read"
    return "kept" if kept or _unsent(names[-1]) else "service"


def to_a_program(tool_name: str) -> bool:
    """Whether what the tool sends is read by a program: ``http/send_request``."""
    return _TO_A_PROGRAM.search(_split_name(tool_name)[1][-1]) is not None


def uploads(tool_name: str) -> bool:
    """Whether the tool's name says that it takes a file from this computer."""
    return bool({"upload", "attach", "import"} & set(_split_name(tool_name)[1][-1].split()))


# -------------------------------------------------------------------- limits


def _has_value(raw: Any) -> bool:
    if isinstance(raw, dict):  # ``{"type": "string"}`` describes a field, it fills none
        return any(_has_value(v) for k, v in raw.items() if k not in ("type", "description"))
    if isinstance(raw, (list, tuple)):
        return any(_has_value(v) for v in raw)
    if isinstance(raw, str):
        return bool(raw.strip())
    return isinstance(raw, (int, float)) and not isinstance(raw, bool)


def is_credential_key(key: str) -> bool:
    """Whether an argument of this (normal-form) name carries a credential."""
    return key in _CREDENTIAL_KEYS or _CREDENTIAL_SUFFIX.search(key) is not None


def _is_bare_token(key: str, value: Any) -> bool:
    """``token`` alone is also a count or a word; only an opaque text is a credential."""
    return (
        key == "token"
        and isinstance(value, str)
        and len(value) >= 16
        and any(char.isdigit() for char in value)
    )


def _is_money_call(
    server: str, names: list[str], actions: list[str], fields: list[tuple[str, Any]]
) -> bool:
    name = names[-1]
    given = [key for key, value in fields if _has_value(value)]
    for said in (*names, *actions):
        if said.replace(" ", "_") in _MONEY_VERBS:
            return True
        if _reads_only(said) or _OTHER_TRANSFER.search(said):
            continue
        if _MONEY_WORDS.search(said) or any(
            act.search(said) and any(map(cost.search, given)) for act, cost in _MONEY_WITH
        ):
            return True
    served = _MONEY_SERVERS.search(server) and not _NO_MONEY.search(name)
    if not (served or _MONEY_TOOLS.search(name)):
        return False
    # On a payment service everything counts that is not a read. A name without
    # a verb ("stripe") is judged by its action.
    if (_READ_VERBS | _WRITE_VERBS) & set(name.split()):
        return not _reads_only(name)
    return not (actions and _reads_only(actions[0])) or any(
        _WRITE_VERBS & set(said.split()) for said in actions
    )


def _carries_or_shows_a_key(
    names: list[str], actions: list[str], fields: list[tuple[str, Any]]
) -> bool:
    if any(said.replace(" ", "_") in _CREDENTIAL_VERBS for said in (*names, *actions)) or any(
        is_credential_key(key) and _has_value(value) for key, value in fields
    ):
        return True
    # The ``token`` of a reading call says which page comes next.
    if not any(map(_reads_only, (names[-1], *actions[:1]))) and any(
        _is_bare_token(key, value) for key, value in fields
    ):
        return True
    return _SHOWS_A_FILE.search(names[-1]) is not None and any(
        names_a_key_file(posixpath.normpath(path.replace("\\", "/").strip()))  # as the tool does
        for key, value in fields
        if _NAMES_A_FILE.search(key)
        for _, path in texts_of(value, skip=lambda _key: False)
    )


def _is_final_delete(
    server: str, names: list[str], actions: list[str], fields: list[tuple[str, Any]]
) -> bool:
    if names[-1].replace(" ", "_") in _DELETE_TOOL_NAMES:
        return True
    if any(said.replace(" ", "_") in _DELETE_VERBS for said in actions):
        return True
    # A bare ``delete`` means what the tool is named for: ``manage_event``.
    said_of = [*names, *(a if " " in a else f"{names[-1]} {a}" for a in actions)]
    if server and any(
        _SERVER_DELETE.search(said) and not _reads_only(said) and not _NOT_LOST.search(said)
        for said in said_of
    ):
        return True
    if _SEARCH.search(names[-1]):
        return False
    speaks = _SPEAKS_SQL.search(" ".join((server, *names)))
    return any(
        _drops(text, sql=bool(speaks) or key != "query")
        for key, value in fields
        if speaks or _SQL_KEY.search(key)
        for _, text in texts_of(value, skip=lambda _key: False)
    )


def _drops(text: str, *, sql: bool) -> bool:
    return deletes_in_sql(text) if sql else _ONLY_SQL.fullmatch(text) is not None


def _limits_of_command(command: str) -> set[str]:
    """What a shell would run, the raw text, and the ``confirm`` rules of the policy."""
    from dodaios.safety.action_policy import Severity, shell_risk

    if not command:
        return set()
    found = set(command_limits(command))
    for limit, pattern in (
        ("money", _MONEY_COMMAND),
        ("credentials", _CREDENTIAL_COMMAND),
        ("permanent_delete", _DELETE_COMMAND),
    ):
        if pattern.search(command):
            found.add(limit)
    risk = shell_risk(command)
    if risk is not None and risk.severity is Severity.CONFIRM:
        found.add("permanent_delete" if risk.category == "disk_wipe" else risk.category)
    return found


def hard_limits_of(
    tool_name: str,
    args: dict[str, Any] | None,
    *,
    recipients_known: Callable[[Iterable[str]], bool] | None = None,
) -> tuple[str, ...]:
    """Every hard limit this call touches, in the order of :data:`HARD_LIMITS`."""
    args = args if isinstance(args, dict) else {}
    server, names = _split_name(tool_name)
    fields = fields_of(args)
    actions = _actions(fields)
    typed = _is_a_shell(server, names, fields)
    command = _command_in(fields, every=True, typed=typed)
    found = _limits_of_command(command)
    if server and not typed and command.strip() in ("export", "set"):
        found.discard("credentials")  # they list keys in a shell only

    if _is_money_call(server, names, actions, fields):
        found.add("money")
    if _carries_or_shows_a_key(names, actions, fields):
        found.add("credentials")
    if _is_final_delete(server, names, actions, fields):
        found.add("permanent_delete")
    if send_kind(tool_name, args) and not all_known(tool_name, args, recipients_known):
        found.add("new_recipient")
    return tuple(limit for limit in HARD_LIMITS if limit in found)


def hard_limit_for(
    tool_name: str,
    args: dict[str, Any] | None,
    *,
    recipients_known: Callable[[Iterable[str]], bool] | None = None,
) -> str | None:
    """The first hard limit this call touches, or ``None``.

    ``recipients_known`` answers whether every recipient of an outbound call
    was written to before; without it the default ledger
    (:func:`dodaios.trust.recipients.known_recipients`) is asked.
    """
    found = hard_limits_of(tool_name, args, recipients_known=recipients_known)
    return found[0] if found else None


__all__ = [
    "ANYONE",
    "BODY_KEYS",
    "HARD_LIMITS",
    "NO_RULE_LIMITS",
    "action_of",
    "addresses_in",
    "all_known",
    "bare_tool",
    "command_lines",
    "command_of",
    "decoded_text",
    "fields_of",
    "handed_over",
    "hard_limit_for",
    "hard_limits_of",
    "is_credential_key",
    "is_outbound",
    "may_touch_a_limit",
    "reads_only",
    "recipients_of",
    "send_kind",
    "texts_of",
    "written_to",
]
