"""gmail tool — read + send mail via the Gmail REST API.

Wired Node-free: the marketplace's PKCE-loopback flow stores the user's Gmail
OAuth token in the credential store (key ``plugin_gmail_tokens``); this tool
reads that access token and calls the Gmail REST API directly. Keeping it in
the marketplace token model is what satisfies the "stays connected until you
disconnect" requirement (the refresh scheduler keeps the token fresh).

Router-tier tool (persona-mandate set), like ``search_web`` — risk_tier ``ask``
because sending mail is consequential (echo-confirm before send).
"""
from __future__ import annotations

import base64
import logging
from collections.abc import Awaitable, Callable
from email import policy
from email.message import EmailMessage
from typing import Any
from urllib.parse import quote

from dodaios.core.branding import HTTP_USER_AGENT
from dodaios.core.protocols import ExecutionContext, ToolResult

log = logging.getLogger(__name__)

_GMAIL_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
#: Where a message opens in Gmail on the web.
_GMAIL_WEB = "https://mail.google.com/mail/"
#: Cached connected address from the most recent profile lookup (display hint only).
_LAST_KNOWN_ACCOUNT: str = ""

# User-facing error strings (English per AGENTS.md; the brain rephrases to the
# user's language). Kept distinct so the brain can tell "never connected" from
# "was connected, token died — reconnect".
_NOT_CONNECTED = "Gmail is not connected — connect it in the Plugins view."
_NEEDS_RECONNECT = (
    "Gmail authorization expired and could not be renewed — "
    "please reconnect Gmail in the Plugins view."
)

# A raw Gmail ``format=full`` message is ~20k+ chars of Received/ARC/DKIM
# headers, the full MIME part tree and base64 body — feeding it into the model
# context slowed a voice turn to ~20 s and added no answer value (live bug
# 2026-07-01 "Was steht alles in meinen E-Mails drin?"). We project a read down
# to the fields that actually answer a mail question and cap the plain-text body.
_GMAIL_BODY_CHAR_CAP = 20_000


def _decode_b64url(data: str) -> str:
    try:
        return base64.urlsafe_b64decode(data.encode("ascii")).decode("utf-8", "replace")
    except (ValueError, AttributeError):  # an undecodable body part reads as empty
        return ""


# CRLF line ends and a 7-bit-safe wire form (quoted-printable or base64 for a
# non-ASCII body); ``policy.SMTP`` alone would send the body as raw 8-bit.
_MIME_POLICY = policy.SMTP.clone(cte_type="7bit")


def _one_line(value: str) -> str:
    """Fold any line break into a space: a header value may not contain one
    (``EmailMessage`` refuses it, and it would allow header injection)."""
    return " ".join(str(value or "").splitlines()).strip()


def _join_addr(raw: Any) -> str:
    """Normalize a string or list of addresses into a comma-separated header."""
    if isinstance(raw, (list, tuple)):
        return ", ".join(str(item).strip() for item in raw if str(item).strip())
    return str(raw or "").strip()


def _build_raw_message(
    *,
    to: str,
    subject: str,
    body: str,
    cc: str = "",
    bcc: str = "",
    in_reply_to: str = "",
    references: str = "",
    from_address: str = "",
) -> str:
    """Build the base64url ``raw`` field for ``messages/send`` or ``drafts``.

    The message goes through ``EmailMessage`` so every header and the body are
    properly encoded: a non-ASCII subject or display name becomes an RFC 2047
    encoded-word, and the body gets ``Content-Type: text/plain; charset=utf-8``
    with a 7-bit-safe transfer encoding. Hand-concatenated headers carried raw
    UTF-8 bytes, which Gmail read as Latin-1 (mojibake such as ``Ã¤``).
    """
    msg = EmailMessage(policy=_MIME_POLICY)
    if from_address and _one_line(from_address):
        msg["From"] = _one_line(from_address)
    if to and _one_line(to):
        msg["To"] = _one_line(to)
    if cc and _one_line(cc):
        msg["Cc"] = _one_line(cc)
    if bcc and _one_line(bcc):
        msg["Bcc"] = _one_line(bcc)
    msg["Subject"] = _one_line(subject)
    if in_reply_to and _one_line(in_reply_to):
        msg["In-Reply-To"] = _one_line(in_reply_to)
    if references and _one_line(references):
        msg["References"] = _one_line(references)
    msg.set_content(str(body or ""), charset="utf-8")
    return base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")


def _strip_html(html: str) -> str:
    import re

    text = re.sub(r"<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", text).strip()


def _find_part_data(payload: dict[str, Any], mime: str) -> str | None:
    """Depth-first search for the first MIME part of ``mime`` that carries body
    data, returning the raw base64url string (or ``None``)."""
    if payload.get("mimeType") == mime:
        data = (payload.get("body") or {}).get("data")
        if data:
            return data
    for part in payload.get("parts") or []:
        found = _find_part_data(part, mime)
        if found:
            return found
    return None


def _slim_gmail_message(raw: dict[str, Any]) -> dict[str, Any]:
    """Project a raw Gmail ``format=full`` message to sender/recipients/subject/
    date/label-state/snippet plus a decoded, length-capped plain-text body.
    Prefers a ``text/plain`` part; falls back to a stripped ``text/html`` part."""
    payload = raw.get("payload") or {}
    headers = {
        (h.get("name") or "").lower(): h.get("value", "")
        for h in (payload.get("headers") or [])
    }
    plain = _find_part_data(payload, "text/plain")
    if plain:
        body = _decode_b64url(plain)
    else:
        html = _find_part_data(payload, "text/html")
        body = _strip_html(_decode_b64url(html)) if html else ""
    if len(body) > _GMAIL_BODY_CHAR_CAP:
        body = body[:_GMAIL_BODY_CHAR_CAP] + "… [truncated]"
    return {
        "id": raw.get("id"),
        "threadId": raw.get("threadId"),
        "labelIds": raw.get("labelIds", []),
        "from": headers.get("from", ""),
        "to": headers.get("to", ""),
        "cc": headers.get("cc", ""),
        "subject": headers.get("subject", ""),
        "date": headers.get("date", ""),
        "message_id_header": headers.get("message-id", ""),
        "snippet": raw.get("snippet", ""),
        "body": body,
    }


def gmail_web_link(message_id: str, account: str | None = None, *, folder: str = "all") -> str:
    """The address that opens a message (or draft) in Gmail on the web.

    With the account's address the link opens that account even when the
    browser is signed in to several (``?authuser=``; Gmail keeps the
    ``#all/<id>`` part through its redirect). Without it the link opens the
    browser's first account.
    """
    target = quote(message_id, safe="")
    section = "drafts" if folder == "drafts" else "all"
    if account:
        return f"{_GMAIL_WEB}?authuser={quote(account, safe='@')}#{section}/{target}"
    return f"{_GMAIL_WEB}u/0/#{section}/{target}"


def cached_account_address() -> str:
    """Most recently observed Gmail address (never performs network I/O)."""
    return _LAST_KNOWN_ACCOUNT


def _default_token_provider() -> str | None:
    from dodaios.core.plugin_token_store import TokenStore

    tokens = TokenStore().load("gmail")
    return tokens.access if tokens is not None else None


async def _default_refresher(observed_access_token: str | None = None) -> bool:
    """Refresh the stored Gmail token in place. Returns True on success.

    On an un-healable failure (revoked / invalid_client / placeholder client)
    it flags ``needs_reauth`` on the stored token so the Plugins view stops
    showing a green "connected" that lies and offers a Reconnect instead.
    Best-effort: any error returns False, never raises into the tool."""
    from dodaios.core.plugin_token_store import TokenStore
    from dodaios.marketplace.connect_helpers import build_handler_from_catalog
    from dodaios.marketplace.refresh_scheduler import refresh_plugin_token

    store = TokenStore()
    attempt = await refresh_plugin_token(
        "gmail",
        store,
        build_handler_from_catalog,
        force=True,
        observed_access_token=observed_access_token,
    )
    return attempt.usable

class GmailRestTool:
    name: str = "gmail"
    risk_tier: str = "ask"
    description: str = (
        "Read, send, organize and delete email in the user's connected Gmail ('check my "
        "mail', 'mail from X', 'send an email to X', 'archive that', 'delete it "
        "permanently'). Actions: list_messages (search), get_message (by id), send_message, "
        "create_draft (ONLY when the user explicitly asks to save straight to their Gmail "
        "Drafts folder; to draft or propose a reply for review in chat, emit a `jarvis-draft` "
        "block instead of calling create_draft), modify_message (labels by id: "
        "archive = remove INBOX, mark read = remove UNREAD, star = add STARRED), trash_message "
        "(reversible), delete_message (permanent). Pass cc, bcc, thread_id, in_reply_to and "
        "reply_quote on send_message when replying so the approval draft card shows the reply "
        "context. Results carry `url` (where the mail opens in Gmail): link the mail you sent "
        "or name. Needs the Gmail plugin connected."
    )
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": [
                    "list_messages",
                    "get_message",
                    "send_message",
                    "create_draft",
                    "modify_message",
                    "trash_message",
                    "delete_message",
                ],
                "default": "list_messages",
            },
            "query": {"type": "string", "description": "Gmail search query (list_messages)"},
            "max_results": {"type": "integer", "default": 50},
            "message_id": {
                "type": "string",
                "description": "message id (get/modify/trash/delete_message)",
            },
            "from": {
                "type": "string",
                "description": "optional sender alias (send_message/create_draft)",
            },
            "to": {"type": "string", "description": "recipient (send_message/create_draft)"},
            "cc": {"type": "string", "description": "optional Cc recipients"},
            "bcc": {"type": "string", "description": "optional Bcc recipients"},
            "subject": {"type": "string"},
            "body": {"type": "string"},
            "thread_id": {"type": "string", "description": "optional Gmail threadId for replies"},
            "in_reply_to": {
                "type": "string",
                "description": "optional Message-ID header for replies",
            },
            "references": {
                "type": "string",
                "description": "optional References header for replies",
            },
            "reply_quote": {
                "type": "string",
                "description": (
                    "short excerpt of the replied message (shown on the send_message approval card)"
                ),
            },
            "add_labels": {
                "type": "array",
                "items": {"type": "string"},
                "description": "label ids to add (modify_message), e.g. ['STARRED']",
            },
            "remove_labels": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "label ids to remove (modify_message): ['INBOX'] archives, "
                    "['UNREAD'] marks read"
                ),
            },
        },
        "required": ["action"],
    }

    def __init__(
        self,
        access_token_provider: Callable[[], str | None] | None = None,
        transport: Any | None = None,
        token_refresher: Callable[[], Awaitable[bool]] | None = None,
    ) -> None:
        from ._http_pool import HttpClientPool

        self._token_provider = access_token_provider or _default_token_provider
        self._transport = transport
        self._refresher = token_refresher
        # Keep-alive pool: reuse one client (one warm TLS connection to Gmail)
        # across list/get/send instead of a fresh handshake per request. The
        # tool is built once per BrainManager, so the connection stays warm for
        # the whole session (a read is list_messages + get_message = 2 hops).
        self._pool = HttpClientPool(transport=transport)
        # The connected account's address, read once for the web links
        # (``""`` once a lookup failed, so a broken lookup is not retried per call).
        self._account: str | None = None

    # -- internal helpers ---------------------------------------------------

    def _bearer(self) -> dict[str, str] | None:
        token = self._token_provider()
        if not token:
            return None
        return {"Authorization": f"Bearer {token}", "User-Agent": HTTP_USER_AGENT}

    async def _with_auth_retry(
        self, do_call: Callable[[dict[str, str]], Awaitable[Any]]
    ) -> Any:
        """Run an authenticated Gmail call; on a 401 refresh once and retry.

        Centralises the self-heal so every action (list/get/send) recovers from
        an expired access token instead of returning a hard auth error. Returns
        the call's JSON on success, or a ``{"error": ...}`` dict the caller maps
        to a ToolResult."""
        import httpx

        headers = self._bearer()
        if headers is None:
            return {"error": _NOT_CONNECTED}
        try:
            return await do_call(headers)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 401:
                raise
        # 401 — token likely expired. Try exactly one refresh + retry.
        observed_token = headers["Authorization"].removeprefix("Bearer ")
        try:
            if self._refresher is None:
                refreshed = bool(await _default_refresher(observed_token))
            else:
                refreshed = bool(await self._refresher())
        except Exception:  # broad-except: refresher must never crash the tool
            log.warning("_with_auth_retry: refresher must never crash the tool", exc_info=True)
            refreshed = False
        if not refreshed:
            return {"error": _NEEDS_RECONNECT}
        headers = self._bearer()
        if headers is None:
            return {"error": _NEEDS_RECONNECT}
        return await do_call(headers)

    async def _get(self, path: str, params: dict[str, Any], headers: dict[str, str]):
        client = self._pool.client()
        resp = await client.get(f"{_GMAIL_BASE}{path}", params=params, headers=headers)
        resp.raise_for_status()
        return resp.json()

    async def _post(self, path: str, json_body: dict[str, Any], headers: dict[str, str]):
        client = self._pool.client()
        resp = await client.post(f"{_GMAIL_BASE}{path}", json=json_body, headers=headers)
        resp.raise_for_status()
        # A 204 (e.g. trash returns a body; permanent delete returns 204 no body)
        # has no JSON — guard so the caller gets a stable ack either way.
        if resp.status_code == 204 or not resp.content:
            return {}
        return resp.json()

    async def _delete(self, path: str, headers: dict[str, str]):
        client = self._pool.client()
        resp = await client.delete(f"{_GMAIL_BASE}{path}", headers=headers)
        resp.raise_for_status()
        return {}

    # -- public actions (also directly unit-testable) -----------------------

    async def list_messages(self, *, query: str = "", max_results: int = 50) -> dict[str, Any]:
        return await self._with_auth_retry(
            lambda headers: self._get(
                "/messages", {"q": query, "maxResults": max_results}, headers
            )
        )

    async def get_message(self, *, message_id: str) -> dict[str, Any]:
        return await self._with_auth_retry(
            lambda headers: self._get(
                f"/messages/{message_id}", {"format": "full"}, headers
            )
        )

    async def _send_or_draft(
        self,
        endpoint: str,
        *,
        wrap_message: bool,
        to: str = "",
        subject: str = "",
        body: str = "",
        cc: str = "",
        bcc: str = "",
        thread_id: str = "",
        in_reply_to: str = "",
        references: str = "",
        from_address: str = "",
    ) -> dict[str, Any]:
        raw = _build_raw_message(
            to=to,
            subject=subject,
            body=body,
            cc=cc,
            bcc=bcc,
            in_reply_to=in_reply_to,
            references=references,
            from_address=from_address,
        )
        msg: dict[str, Any] = {"raw": raw}
        if thread_id:
            msg["threadId"] = _one_line(thread_id)
        payload = {"message": msg} if wrap_message else msg
        return await self._with_auth_retry(lambda headers: self._post(endpoint, payload, headers))

    async def send_message(self, **kwargs: Any) -> dict[str, Any]:
        return await self._send_or_draft("/messages/send", wrap_message=False, **kwargs)

    async def create_draft(self, **kwargs: Any) -> dict[str, Any]:
        return await self._send_or_draft("/drafts", wrap_message=True, **kwargs)

    async def modify_message(
        self,
        *,
        message_id: str,
        add_labels: list[str] | None = None,
        remove_labels: list[str] | None = None,
    ) -> dict[str, Any]:
        body = {
            "addLabelIds": list(add_labels or []),
            "removeLabelIds": list(remove_labels or []),
        }
        return await self._with_auth_retry(
            lambda headers: self._post(f"/messages/{message_id}/modify", body, headers)
        )

    async def trash_message(self, *, message_id: str) -> dict[str, Any]:
        return await self._with_auth_retry(
            lambda headers: self._post(f"/messages/{message_id}/trash", {}, headers)
        )

    async def delete_message(self, *, message_id: str) -> dict[str, Any]:
        """Permanent, irreversible delete (needs the full ``mail.google.com`` scope)."""
        return await self._with_auth_retry(
            lambda headers: self._delete(f"/messages/{message_id}", headers)
        )

    async def account_address(self) -> str:
        """The connected account's address (``users/me/profile``), or ``""`` when unknown."""
        if self._account is None:
            self._account = ""
            try:
                profile = await self._with_auth_retry(
                    lambda headers: self._get("/profile", {}, headers)
                )
            except Exception as exc:  # broad-except: a link without the account still opens Gmail
                log.debug("Gmail profile lookup failed: %s", type(exc).__name__)
                profile = {}
            address = profile.get("emailAddress") if isinstance(profile, dict) else None
            if isinstance(address, str) and "@" in address:
                global _LAST_KNOWN_ACCOUNT
                self._account = address
                _LAST_KNOWN_ACCOUNT = address
        return self._account

    async def _with_links(self, action: str, out: dict[str, Any]) -> dict[str, Any]:
        """``out`` with a ``url`` on each message: where the person sees it in Gmail.

        The assistant links the mail it sent or found in its reply, so the
        person can check it with one click (``LINK_GUIDANCE``).
        """
        if action == "list_messages":
            messages = [m for m in out.get("messages") or [] if isinstance(m, dict) and m.get("id")]
            if not messages:
                return out
            account = await self.account_address()
            for message in messages:
                target = str(message.get("threadId") or message["id"])
                message["url"] = gmail_web_link(target, account)
            return out
        if action == "create_draft":
            raw_msg = out.get("message")
            draft_msg: dict[str, Any] = raw_msg if isinstance(raw_msg, dict) else {}
            draft_target = draft_msg.get("id") or draft_msg.get("threadId") or out.get("id")
            if not draft_target:
                return out
            return {
                **out,
                "draft": True,
                "url": gmail_web_link(
                    str(draft_target), await self.account_address(), folder="drafts"
                ),
            }
        msg_target = out.get("threadId") or out.get("id")
        if not msg_target:
            return out
        return {**out, "url": gmail_web_link(str(msg_target), await self.account_address())}

    # -- Tool protocol ------------------------------------------------------

    def risk_tier_for_args(self, args: dict[str, Any]) -> str:
        """Per-action risk tier (consulted by ``RiskTierEvaluator``).

        Only ``send_message`` is consequential — it keeps the ``ask`` tier and
        the two-turn echo-confirm before sending. Reads (``list_messages`` /
        ``get_message``) are ``safe`` so a morning briefing can check unread
        mail without a spurious send confirmation (forensic 2026-06-19,
        session dc533e39). An unrecognised action stays conservative
        (``ask``), never silently safe."""
        action = (args.get("action") or "list_messages").strip()
        if action in ("list_messages", "get_message"):
            return "safe"
        # Reversible organization (archive / label / mark read, saving a draft,
        # and Trash — which Gmail keeps recoverable for 30 days) is audited but
        # unprompted, so a cleanup pass or draft save doesn't nag. Only send
        # (outbound) and permanent delete (irreversible) keep the confirmation.
        # Unknown → conservative.
        if action in ("modify_message", "trash_message", "create_draft"):
            return "monitor"
        return "ask"  # send_message / delete_message / unknown

    @staticmethod
    def _compose_kwargs(args: dict[str, Any]) -> dict[str, str]:
        return {
            "to": _join_addr(args.get("to")),
            "subject": str(args.get("subject") or ""),
            "body": str(args.get("body") or ""),
            "cc": _join_addr(args.get("cc")),
            "bcc": _join_addr(args.get("bcc")),
            "thread_id": str(args.get("thread_id") or ""),
            "in_reply_to": str(args.get("in_reply_to") or ""),
            "references": str(args.get("references") or ""),
            "from_address": str(args.get("from") or ""),
        }

    async def _dispatch_action(
        self, action: str, args: dict[str, Any]
    ) -> dict[str, Any] | ToolResult:
        if action == "list_messages":
            return await self.list_messages(
                query=args.get("query", ""),
                max_results=int(args.get("max_results", 50)),
            )
        if action == "send_message":
            if not args.get("to"):
                return ToolResult(success=False, output=None, error="recipient 'to' missing")
            return await self.send_message(**self._compose_kwargs(args))
        if action == "create_draft":
            return await self.create_draft(**self._compose_kwargs(args))
        if action in ("get_message", "modify_message", "trash_message", "delete_message"):
            mid = args.get("message_id")
            if not mid:
                return ToolResult(success=False, output=None, error="message_id missing")
            if action == "get_message":
                return await self.get_message(message_id=mid)
            if action == "modify_message":
                return await self.modify_message(
                    message_id=mid,
                    add_labels=args.get("add_labels") or [],
                    remove_labels=args.get("remove_labels") or [],
                )
            if action == "trash_message":
                return await self.trash_message(message_id=mid)
            return await self.delete_message(message_id=mid)
        return ToolResult(success=False, output=None, error=f"unknown action {action!r}")

    def read_only_for_args(self, args: dict[str, Any]) -> bool:
        return self.risk_tier_for_args(args) == "safe"  # only its reads are

    async def execute(self, args: dict[str, Any], ctx: ExecutionContext) -> ToolResult:
        action = (args.get("action") or "list_messages").strip()
        if action not in ("list_messages", "get_message"):
            from dodaios.marketplace.read_only import is_plugin_read_only, read_only_error

            if is_plugin_read_only("gmail"):
                return ToolResult(success=False, output=None, error=read_only_error("Gmail"))
        try:
            out = await self._dispatch_action(action, args)
        except Exception as exc:  # broad-except: failed; carrying on with the fallback
            log.warning("execute: failed; carrying on with the fallback", exc_info=True)
            return ToolResult(success=False, output=None, error=str(exc))

        if isinstance(out, ToolResult):
            return out

        if isinstance(out, dict) and out.get("error"):
            return ToolResult(success=False, output=None, error=out["error"])
        # A read returns the whole raw message; slim it before it reaches the
        # brain's context (list_messages is already just IDs, send returns a tiny
        # ack — neither needs projecting).
        if action == "get_message" and isinstance(out, dict):
            out = _slim_gmail_message(out)
        if (
            action in ("list_messages", "get_message", "send_message", "create_draft")
            and isinstance(out, dict)
        ):
            out = await self._with_links(action, out)
        return ToolResult(success=True, output=out)
