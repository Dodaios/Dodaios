"""The phone companion: pairing, paired devices, and the lead conversation for a phone.

Two halves with two credentials:

* ``/api/mobile/pair/code``, ``/api/mobile/devices*``, ``/api/mobile/status``,
  ``/api/mobile/whatsapp`` are the DESKTOP's: the person at the window mints a
  pairing code and manages phones. They sit behind the ordinary outer boundary
  (session cookie or local open access) like every other settings route.
* ``/api/mobile/app/*`` is the PHONE's: every call carries the device token a
  redeemed pairing code answered with (``Authorization: Bearer mdt_...``).
  :mod:`dodaios.ui.web.surface_security` accepts that token for this prefix
  only; :func:`require_device` checks it again here and names the device.
  ``POST /api/mobile/pair/redeem`` is the one call a not-yet-paired phone may
  make, and it needs a live code.

A phone token never opens the desktop routes, the Control API or a WebSocket.
Plain HTTP is accepted from private (LAN) addresses only; from anywhere else
the companion needs HTTPS (see ``docs/mobile-companion.md``).
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import re
import socket
from datetime import UTC
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from dodaios.core.http_guard import names_public_host
from dodaios.mobile.devices import PairedDevice, PairingError, PushSubscription, get_devices
from dodaios.ui.web.mobile_extended_routes import build_extended_router
from dodaios.ui.web.surface_security import (
    MOBILE_COOKIE_NAME,
    build_clear_mobile_cookie_header,
    build_mobile_cookie_header,
)

log = logging.getLogger(__name__)

router = APIRouter(tags=["mobile"])

#: Where the frontend build puts the phone app (``frontend/m/index.html``).
MOBILE_INDEX = Path(__file__).resolve().parent / "dist" / "m" / "index.html"
#: Phone-facing prefix: the only paths a device token opens.
APP_PREFIX = "/api/mobile/app/"
_LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})
_MAX_VOICE_NOTE_BYTES = 16_000 * 2 * 120  # two minutes of 16 kHz int16 mono


def _json(value: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(value, status_code=status, headers={"Cache-Control": "no-store"})


def _failure(exc: PairingError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


# --------------------------------------------------------------- transport


#: An IPv4 or IPv6 address inside a header value, without its port or brackets.
_ADDRESS_RE = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}|[0-9a-fA-F:]*:[0-9a-fA-F:.]+")


def _is_public(host: str) -> bool | None:
    """Whether ``host`` is an address on the internet; ``None`` when it is no address."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:  # a name, or a word of a header that only looks like one
        return None
    if isinstance(address, ipaddress.IPv6Address) and (address.sixtofour or address.teredo):
        return True  # an IPv4 client of the internet, tunnelled
    return not (address.is_private or address.is_loopback or address.is_link_local)


#: Private VPNs, but providers' networks too: no stranger when a proxy in front names it
#: as its client, maybe one when it calls directly.
_VPN_NET = ipaddress.ip_network("100.64.0.0/10")


def _names_a_public_client(request: Request) -> bool:
    """Whether a proxy in front says that its own client is on the internet."""
    return any(
        _is_public(found) and ipaddress.ip_address(found) not in _VPN_NET
        for name, value in request.headers.items()
        if name == "forwarded" or name.endswith(("-for", "-ip", "clientip"))
        for found in _ADDRESS_RE.findall(value)
    )


def _names_https(request: Request) -> bool:
    """Whether a proxy in front says that its client came over HTTPS."""
    proto = request.headers.get("x-forwarded-proto")
    if proto is None:
        first = request.headers.get("forwarded", "").partition(",")[0]
        found = re.search(r'(?:^|;)\s*proto="?(\w+)', first, re.IGNORECASE)
        proto = found[1] if found else ""
    return proto.partition(",")[0].strip().lower() == "https"


def transport_allowed(request: Request) -> bool:
    """HTTPS anywhere; plain HTTP only from a private (LAN) or loopback client.

    A proxy on this computer or in this network has a private address itself, so
    what it says about its client counts: HTTPS, or an address on the internet.
    """
    if request.url.scheme in {"https", "wss"}:
        return True
    peer = str(request.client[0]) if request.client else ""
    if peer != "localhost" and _is_public(peer) is not False:
        return False
    return _names_https(request) or not _names_a_public_client(request)


def _require_transport(request: Request) -> None:
    if not transport_allowed(request):
        raise HTTPException(
            403, "The phone companion needs HTTPS outside your own network."
        )


def _bearer(request: Request) -> str | None:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and token.strip():
        return token.strip()
    return None


def _device_credential(request: Request) -> tuple[str | None, bool]:
    """Return ``(token, from_bearer)`` from Authorization header or HttpOnly mobile cookie."""
    bearer = _bearer(request)
    if bearer is not None:
        return bearer, True
    cookie = (request.cookies.get(MOBILE_COOKIE_NAME) or "").strip()
    return (cookie or None), False


def require_device(request: Request) -> PairedDevice:
    """FastAPI dependency: the paired phone behind this call, or 401."""
    _require_transport(request)
    token, from_bearer = _device_credential(request)
    device = get_devices().authenticate(token)
    if device is None:
        raise HTTPException(
            401,
            "This phone is not paired. Scan the pairing code in Settings → Phone.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if from_bearer and token is not None and not request.cookies.get(MOBILE_COOKIE_NAME):
        # Remember legacy Bearer callers so /api/mobile/app/me can upgrade them
        # to the HttpOnly cookie seamlessly.
        request.state.mobile_upgrade_token = token
    devices = get_devices()
    try:
        devices.touch(device.id)
        devices.note_presence(device.id)
    except Exception:  # noqa: BLE001 — a stamp is never worth failing a call
        log.debug("mobile: last-seen/presence stamp failed", exc_info=True)
    return device


# ------------------------------------------------------------ desktop side


def _bind_host() -> str:
    return (os.environ.get("JARVIS_BIND_HOST") or "127.0.0.1").strip() or "127.0.0.1"


def lan_addresses() -> list[str]:
    """This machine's private IPv4 addresses, the one with a default route first."""
    found: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # TEST-NET; nothing is sent
            found.append(probe.getsockname()[0])
    except OSError:  # no default route: the host list below still answers
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(str(info[4][0]))
    except OSError:  # a host without a resolvable name has no extra addresses
        pass
    out: list[str] = []
    for host in found:
        try:
            address = ipaddress.ip_address(host)
        except ValueError:  # getaddrinfo answered a name, not an address: skip it
            continue
        if address.is_loopback or address.is_link_local or host in out:
            continue
        if address.is_private:
            out.append(host)
    return out


def _port(request: Request) -> int:
    return int(request.url.port or (443 if request.url.scheme == "https" else 80))


def _assistant_name(request: Request) -> str:
    from dodaios.brain.assistant_name import resolve_assistant_name
    from dodaios.core.branding import DEFAULT_ASSISTANT_NAME

    config = getattr(request.app.state, "config", None)
    try:
        return resolve_assistant_name(config) if config is not None else DEFAULT_ASSISTANT_NAME
    except Exception:  # noqa: BLE001 — the neutral word is a fine name
        return DEFAULT_ASSISTANT_NAME


def _public_origin(request: Request) -> str:
    """The origin the app is actually served on — the one a phone can reach.

    Behind a private HTTPS ingress the request Host is the configured public
    hostname, so this is the QR's origin; on a LAN bind it is the address the
    desktop itself used, which the per-LAN URLs below improve on.
    """
    url = request.url
    default = 443 if url.scheme == "https" else 80
    # url.netloc keeps bracketed IPv6 hosts and any non-default port intact;
    # only an explicit default port is worth dropping from the QR origin.
    netloc = url.netloc
    if url.port == default:
        netloc = netloc.rsplit(":", 1)[0]
    return f"{url.scheme}://{netloc}"


def _listening(request: Request) -> dict[str, Any]:
    host = _bind_host()
    loopback_only = host in _LOOPBACK
    return {
        "bind_host": host,
        "loopback_only": loopback_only,
        "port": _port(request),
        "https": request.url.scheme == "https",
        "lan_addresses": [] if loopback_only else lan_addresses(),
    }


@router.get("/api/mobile/status", operation_id="mobile_status")
def mobile_status(request: Request) -> JSONResponse:
    """What the Phone settings page shows: paired phones, push readiness, reachability."""
    from dodaios.channels.whatsapp import load_whatsapp_config, whatsapp_status
    from dodaios.mobile.webpush import get_vapid
    from dodaios.ui.web.surface_security import browser_login_required

    devices = get_devices()
    try:
        push_key = get_vapid().public_key_b64url()
    except Exception:  # noqa: BLE001 — push stays off when the key cannot be written
        log.warning("mobile: VAPID key unavailable", exc_info=True)
        push_key = ""
    return _json(
        {
            "devices": devices.public_devices(),
            "open_codes": devices.open_codes(),
            "push_ready": bool(push_key),
            "listening": _listening(request),
            "origin": _public_origin(request),
            "browser_login_required": browser_login_required(),
            "whatsapp": whatsapp_status(load_whatsapp_config(), request.app.state),
        }
    )


class PairCodeBody(BaseModel):
    """Desktop enrollment input: which existing conversations the phone may see."""

    session_ids: list[str] | None = None


@router.post("/api/mobile/pair/code", operation_id="mobile_pair_code")
def create_pairing_code(request: Request, body: PairCodeBody | None = None) -> JSONResponse:
    """A five-minute, single-use code bound to the selected sessions.

    Every requested session must exist right now; an unknown id fails before
    the code is minted (fail-closed enrollment, AC-01/AC-02).
    """
    session_ids = body.session_ids if body is not None else None
    if session_ids is not None:
        svc = _service(request)
        known = {
            getattr(session, "session_id", None)
            for session in svc.store.list_sessions(500)
        }
        unknown = [sid for sid in session_ids if sid not in known]
        if unknown:
            raise HTTPException(422, "Unknown conversation for this phone.")
    try:
        issued = get_devices().issue_code(session_ids=session_ids)
    except PairingError as exc:
        raise _failure(exc) from exc
    listening = _listening(request)
    if listening["https"]:
        # The configured HTTPS origin (the ingress host the request arrived
        # on) is the only address a phone can reliably reach; LAN addresses
        # would mint links that bypass or miss the ingress.
        urls = [f"{_public_origin(request)}/m/#pair={issued['code']}"]
    else:
        scheme = "http"
        urls = [
            f"{scheme}://{host}:{listening['port']}/m/#pair={issued['code']}"
            for host in listening["lan_addresses"]
        ]
    return _json({**issued, "urls": urls, "listening": listening})


@router.get("/api/mobile/sessions", operation_id="mobile_sessions")
def enrollable_sessions(request: Request) -> JSONResponse:
    """Existing conversations the owner may enroll a phone into (SCR-01).

    Same source ``pair/code`` validates against, so what the picker offers is
    exactly what the code will accept — fail-closed by construction.
    """
    svc = _service(request)
    sessions = svc.store.list_sessions(500)
    return _json(
        {
            "sessions": [
                {
                    "id": session.session_id,
                    "title": session.title or session.session_id,
                    "updated_ms": session.updated_ms,
                }
                for session in sessions
            ]
        }
    )


@router.get("/api/mobile/devices", operation_id="mobile_devices")
def list_devices() -> JSONResponse:
    return _json({"devices": get_devices().public_devices()})


class RenameBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)


@router.patch("/api/mobile/devices/{device_id}", operation_id="mobile_device_rename")
def rename_device(device_id: str, body: RenameBody) -> JSONResponse:
    try:
        return _json(get_devices().rename(device_id, body.name).public())
    except PairingError as exc:
        raise _failure(exc) from exc


@router.delete("/api/mobile/devices/{device_id}", operation_id="mobile_device_revoke")
def revoke_device(device_id: str) -> JSONResponse:
    """Forget a phone: its token and its notifications stop at once."""
    removed = get_devices().revoke(device_id)
    if not removed:
        raise HTTPException(404, "No such phone.")
    return _json({"removed": True})


class WhatsAppBody(BaseModel):
    enabled: bool


@router.get("/api/mobile/whatsapp", operation_id="mobile_whatsapp_status")
def whatsapp_state(request: Request) -> JSONResponse:
    from dodaios.channels.whatsapp import load_whatsapp_config, whatsapp_status

    return _json(whatsapp_status(load_whatsapp_config(), request.app.state))


@router.put("/api/mobile/whatsapp", operation_id="mobile_whatsapp_toggle")
def whatsapp_toggle(request: Request, body: WhatsAppBody) -> JSONResponse:
    """Turn the owner-only WhatsApp channel on or off (applies on the next start)."""
    from dodaios.channels.whatsapp import (
        read_whatsapp_config,
        save_whatsapp_config,
        whatsapp_status,
    )

    try:
        config = read_whatsapp_config()
    except (ValueError, OSError):  # saving would erase the owner the file may name
        detail = "mobile/whatsapp.json cannot be read, so nothing was changed. Repair or delete it."
        return _json({"detail": detail}, 409)
    config.enabled = body.enabled
    save_whatsapp_config(config)
    return _json(whatsapp_status(config, request.app.state))


# --------------------------------------------------------------- the page


@router.get("/m", include_in_schema=False, response_model=None)
@router.get("/m/", include_in_schema=False, response_model=None)
def mobile_page() -> FileResponse | JSONResponse:
    """The installable phone app (a separate, tiny bundle; see ``frontend/m``)."""
    if not MOBILE_INDEX.is_file():
        return _json({"detail": "The phone app is not part of this build."}, 404)
    return FileResponse(
        str(MOBILE_INDEX), headers={"Cache-Control": "no-store, max-age=0"}, media_type="text/html"
    )


# ---------------------------------------------------------------- pairing


class RedeemBody(BaseModel):
    code: str = Field(min_length=1, max_length=64, repr=False)
    name: str = Field(default="Phone", max_length=120)


@router.post("/api/mobile/pair/redeem", operation_id="mobile_pair_redeem")
def redeem_pairing_code(request: Request, body: RedeemBody) -> JSONResponse:
    """Spend a shown code for this phone's HttpOnly device cookie."""
    _require_transport(request)
    try:
        device, token = get_devices().redeem(
            body.code,
            body.name,
            user_agent=request.headers.get("user-agent", ""),
            old_token=_bearer(request),
        )
    except PairingError as exc:
        raise _failure(exc) from exc
    log.info("mobile: a phone paired (%s)", device.id)
    response = _json(
        {
            "paired": True,
            "device": device.public(),
            "assistant_name": _assistant_name(request),
        }
    )
    response.headers.append(
        "set-cookie",
        build_mobile_cookie_header(token, secure=request.url.scheme == "https"),
    )
    return response


# ------------------------------------------------------------- phone side


def _require_lead_chat(device: PairedDevice) -> None:
    """The companion chat is its own grant (``lead.chat``).

    A phone paired before the grant existed, or a legacy record, keeps the
    decision surface only: no prompt, timeline, audio or standing approval —
    a bypassed interface still cannot start work without the capability.
    """
    if not device.has_lead_chat():
        raise HTTPException(403, "This phone has no chat grant.")


def _service(request: Request) -> Any:
    from .agent_chat_routes import _service as chat_service

    svc = chat_service(request)
    try:
        from dodaios.mobile.notify import notifier

        notifier().attach_service(svc)
    except Exception:  # noqa: BLE001 — pushes for notices are optional
        log.debug("mobile: notice listener not attached", exc_info=True)
    return svc


async def _async_service(request: Request) -> Any:
    return await asyncio.to_thread(_service, request)


@router.get("/api/mobile/app/me", operation_id="mobile_me")
def phone_me(
    request: Request, device: PairedDevice = Depends(require_device)  # noqa: B008
) -> JSONResponse:
    from dodaios.mobile.webpush import get_vapid

    try:
        push_key = get_vapid().public_key_b64url()
    except Exception:  # noqa: BLE001 — the phone shows push as unavailable
        push_key = ""
    response = _json(
        {
            "device": device.public(),
            "assistant_name": _assistant_name(request),
            "push_key": push_key,
            "push_subscribed": device.push is not None,
        }
    )
    upgrade_token = getattr(request.state, "mobile_upgrade_token", None)
    if isinstance(upgrade_token, str) and upgrade_token:
        response.headers.append(
            "set-cookie",
            build_mobile_cookie_header(upgrade_token, secure=request.url.scheme == "https"),
        )
    return response


@router.post("/api/mobile/app/unpair", operation_id="mobile_unpair")
def phone_unpair(
    request: Request,
    device: PairedDevice = Depends(require_device),  # noqa: B008
) -> JSONResponse:
    get_devices().revoke(device.id)
    response = _json({"removed": True})
    response.headers.append(
        "set-cookie",
        build_clear_mobile_cookie_header(secure=request.url.scheme == "https"),
    )
    return response


# ------------------------------------------------------------- decisions


def _require_decision_grant(device: PairedDevice) -> None:
    """Only a live V1 grant reads decisions; legacy and unknown versions get 403."""
    if not device.has_decision_grant():
        raise HTTPException(403, "This phone has no decision grant.")


@router.get("/api/mobile/app/decisions", operation_id="mobile_decisions_list")
async def phone_decisions(
    request: Request,
    device: PairedDevice = Depends(require_device),  # noqa: B008
    cursor: str = Query("", max_length=256),
    limit: int = Query(50, ge=1, le=100),
) -> JSONResponse:
    """Pending decisions on the phone's enrolled sessions, as projected now."""
    _require_decision_grant(device)
    from dodaios.mobile import decisions as decisions_mod

    svc = await _async_service(request)
    page = await asyncio.to_thread(
        lambda: decisions_mod.page_decisions(
            svc, device.session_ids, cursor=cursor, limit=limit
        )
    )
    return _json(page)


@router.get("/api/mobile/app/decisions/{decision_id}", operation_id="mobile_decision_get")
async def phone_decision(
    request: Request,
    decision_id: str,
    device: PairedDevice = Depends(require_device),  # noqa: B008
) -> JSONResponse:
    """Current detail of one pending decision; unknown and unenrolled are one 404."""
    _require_decision_grant(device)
    from dodaios.mobile import decisions as decisions_mod

    svc = await _async_service(request)
    found = await asyncio.to_thread(
        decisions_mod.find_decision, svc, device.session_ids, decision_id
    )
    if found is None:
        raise HTTPException(404, "No such pending decision.")
    return _json(found)


_OPERATION_ID = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"


class QuestionAnswersBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: str = Field(pattern=_OPERATION_ID)
    revision: str = Field(min_length=1, max_length=128)
    answers: list[dict[str, Any]] = Field(max_length=20)


class ApprovalOnceBody(BaseModel):
    """Once-only by construction: no scope, edits, review or standing-rule fields."""

    model_config = ConfigDict(extra="forbid")

    operation_id: str = Field(pattern=_OPERATION_ID)
    revision: str = Field(min_length=1, max_length=128)
    decision: str = Field(pattern=r"^(allow_once|deny_once)$")


def _submit_error(exc: Any) -> JSONResponse:
    """Contract Error shape for a refused submission."""
    import uuid as _uuid

    body: dict[str, Any] = {
        "code": exc.code,
        "message": str(exc),
        "correlation_id": _uuid.uuid4().hex[:16],
    }
    if exc.field_errors:
        body["field_errors"] = exc.field_errors
    return _json(body, exc.status)


@router.post(
    "/api/mobile/app/decisions/{decision_id}/answers",
    operation_id="mobile_question_submit",
)
async def phone_question_submit(
    request: Request,
    decision_id: str,
    body: QuestionAnswersBody,
    device: PairedDevice = Depends(require_device),  # noqa: B008
) -> JSONResponse:
    """Commit the whole question card once; the receipt is the authority."""
    _require_decision_grant(device)
    from dodaios.mobile import coordinator

    svc = await _async_service(request)
    try:
        receipt = await coordinator.submit(
            svc,
            device,
            decision_id,
            operation_id=body.operation_id,
            revision=body.revision,
            payload={"answers": body.answers},
        )
    except coordinator.SubmitError as exc:
        return _submit_error(exc)
    return _json(receipt)


@router.post(
    "/api/mobile/app/decisions/{decision_id}/approval",
    operation_id="mobile_approval_once_submit",
)
async def phone_approval_submit(
    request: Request,
    decision_id: str,
    body: ApprovalOnceBody,
    device: PairedDevice = Depends(require_device),  # noqa: B008
) -> JSONResponse:
    """Allow or deny the exact reviewed action once — never a standing rule."""
    _require_decision_grant(device)
    from dodaios.mobile import coordinator

    svc = await _async_service(request)
    try:
        receipt = await coordinator.submit(
            svc,
            device,
            decision_id,
            operation_id=body.operation_id,
            revision=body.revision,
            payload={"decision": body.decision},
        )
    except coordinator.SubmitError as exc:
        return _submit_error(exc)
    return _json(receipt)


@router.get("/api/mobile/app/operations/{operation_id}", operation_id="mobile_operation_get")
async def phone_operation(
    request: Request,
    operation_id: str,
    device: PairedDevice = Depends(require_device),  # noqa: B008
) -> JSONResponse:
    """Reconcile a lost submission response; read-only, never re-dispatches."""
    _require_decision_grant(device)
    from dodaios.mobile import coordinator

    svc = await _async_service(request)
    found = await asyncio.to_thread(
        coordinator.receipt_for_operation, svc, device, operation_id
    )
    if found is None:
        raise HTTPException(404, "No such operation.")
    return _json(found)


@router.get("/api/mobile/app/receipts/{receipt_id}", operation_id="mobile_receipt_get")
async def phone_receipt(
    request: Request,
    receipt_id: str,
    device: PairedDevice = Depends(require_device),  # noqa: B008
) -> JSONResponse:
    """Fetch one receipt this device owns."""
    _require_decision_grant(device)
    from dodaios.mobile import coordinator

    svc = await _async_service(request)
    found = await asyncio.to_thread(coordinator.receipt_by_id, svc, device, receipt_id)
    if found is None:
        raise HTTPException(404, "No such receipt.")
    return _json(found)


def _glance(request: Request) -> dict[str, Any]:
    """What is coming up and what this month has cost, read-only."""
    from datetime import datetime

    from dodaios.memory.vault.runtime import active
    from dodaios.notify import reminders
    from dodaios.ui.web import costs_routes

    items: list[dict[str, Any]] = []
    vault = active()
    if vault is not None:
        for row in reminders.list_due(vault, days=14)[:20]:
            items.append(
                {
                    "id": row.get("id"),
                    "text": row.get("text"),
                    "due_at": row.get("due_at"),
                    "overdue": bool(row.get("overdue")),
                }
            )
    now = datetime.now(UTC)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    summary = costs_routes.get_summary(request, since_ms=int(month_start.timestamp() * 1000))
    totals = summary.totals
    return {
        "reminders": items,
        "spend": {
            "since": month_start.isoformat(),
            "cost_usd": totals.cost_usd,
            "subscription_usd": totals.subscription_usd,
            "tokens_total": totals.tokens_total,
            "eur_per_usd": summary.currency.eur_per_usd,
        },
    }


@router.get("/api/mobile/app/glance", operation_id="mobile_glance")
async def phone_glance(
    request: Request,
    device: PairedDevice = Depends(require_device),  # noqa: B008
) -> JSONResponse:
    """The next reminders and this month's spend, for the phone's glance screen."""
    _require_lead_chat(device)
    return _json(await asyncio.to_thread(_glance, request))


@router.get("/api/mobile/app/lead", operation_id="mobile_lead")
async def phone_lead(
    request: Request,
    device: PairedDevice = Depends(require_device),  # noqa: B008
    tail: int = Query(160, ge=1, le=500),
) -> JSONResponse:
    """The lead conversation folded for a phone screen (newest ``tail`` events)."""
    _require_lead_chat(device)
    from dodaios.agent_chat.lead import lead_session
    from dodaios.mobile.timeline import fold_events

    svc = await _async_service(request)
    session = await asyncio.to_thread(lead_session, svc)
    if session is None:
        raise HTTPException(409, "No chat provider is set up yet.")
    sid = session.session_id
    events = await asyncio.to_thread(svc.store.list_events, sid, tail=tail)
    folded = fold_events(events, running=bool(svc.is_running(sid)))
    folded["session_id"] = sid
    folded["title"] = str(getattr(session, "title", "") or "")
    return _json(folded)


class MessageBody(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)


@router.post("/api/mobile/app/lead/messages", operation_id="mobile_lead_send")
async def phone_send(
    request: Request,
    body: MessageBody,
    device: PairedDevice = Depends(require_device),  # noqa: B008
) -> JSONResponse:
    """Type into the lead conversation from the phone (same queue as the desktop)."""
    _require_lead_chat(device)
    from dodaios.agent_chat.lead import lead_session
    from dodaios.agent_chat.send_queue import QueueFull, send_or_queue

    svc = await _async_service(request)
    session = await asyncio.to_thread(lead_session, svc)
    if session is None:
        raise HTTPException(409, "No chat provider is set up yet.")
    try:
        turn_id, queue_id = await send_or_queue(svc, session.session_id, body.text.strip())
    except QueueFull as exc:
        raise HTTPException(409, "Too many messages are waiting.") from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    log.debug("mobile: a message from phone %s joins the conversation", device.id)
    return _json({"turn_id": turn_id, "queued": bool(queue_id), "session_id": session.session_id})


class ApprovalBody(BaseModel):
    decision: str = Field(pattern=r"^(allow|deny|allow_always)$")
    # Seconds the "always" lasts: 0 = this chat only (a standing rule the
    # Trust page can revoke), >0 = a timed grant that expires on its own.
    ttl_s: int = Field(default=0, ge=0, le=86_400)


@router.post(
    "/api/mobile/app/lead/approvals/{approval_id}", operation_id="mobile_lead_approve"
)
async def phone_approve(
    request: Request,
    approval_id: str,
    body: ApprovalBody,
    device: PairedDevice = Depends(require_device),  # noqa: B008
) -> JSONResponse:
    """Allow or deny one waiting card from the phone.

    ``allow``/``deny`` answer once. ``allow_always`` without ``ttl_s`` saves a
    rule for this chat; with ``ttl_s`` it grants the same tool for that long
    and nothing longer — both stay inside the chat's own approval rules.
    """
    _require_lead_chat(device)
    from dodaios.agent_chat.lead import lead_session

    svc = await _async_service(request)
    session = await asyncio.to_thread(lead_session, svc, create=False)
    if session is None:
        raise HTTPException(404, "No conversation yet.")
    if body.ttl_s and body.decision != "allow_always":
        raise HTTPException(422, "ttl_s only applies to allow_always.")
    try:
        if body.decision == "allow_always":
            ok = svc.resolve_approval(
                session.session_id,
                approval_id,
                "allow_always",
                ttl_s=float(body.ttl_s),
                scope="" if body.ttl_s else "chat",
                breadth="action",
            )
        else:
            ok = svc.resolve_approval(session.session_id, approval_id, body.decision)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not ok:
        closer = getattr(svc, "close_stale_approval", None)
        if callable(closer) and await closer(session.session_id, approval_id):
            raise HTTPException(410, "This request expired and nothing ran.")
        raise HTTPException(404, "No such pending approval.")
    return _json(
        {
            "ok": True,
            "approval_id": approval_id,
            "decision": body.decision,
            "timed_s": body.ttl_s or None,
        }
    )


class MobileInsightFeedbackBody(BaseModel):
    outcome: Literal["acted", "dismissed", "snoozed", "not_useful", "less_like_this"]
    option_id: str = Field(default="", max_length=120)
    option_label: str = Field(default="", max_length=160)
    snooze_minutes: int = Field(default=60, ge=5, le=24 * 60)
    category: str = Field(default="", max_length=80)
    topic: str = Field(default="", max_length=40)


@router.post(
    "/api/mobile/app/lead/insights/{insight_id}/feedback",
    operation_id="mobile_lead_insight_feedback",
)
async def phone_insight_feedback(
    request: Request,
    insight_id: str,
    body: MobileInsightFeedbackBody,
    device: PairedDevice = Depends(require_device),  # noqa: B008
) -> JSONResponse:
    """Record the phone user's response to a proactive insight card."""
    _require_lead_chat(device)
    from dodaios.proactive.engine import get_engine

    svc: Any = getattr(request.app.state, "agent_chat", None)
    has_notice = svc is not None and callable(getattr(svc, "post_notice", None))

    async def _emit(payload: dict[str, Any]) -> None:
        if svc is None or not has_notice:
            return
        from dodaios.agent_chat.lead import lead_session

        try:
            session = await asyncio.to_thread(lead_session, svc, create=False)
            if session is not None:
                await svc.post_notice(session.session_id, payload)
        except Exception:  # broad-except: feedback stays recorded even if notice fails
            log.debug("mobile: proactive insight settlement notice failed", exc_info=True)

    try:
        result = await get_engine().record_feedback(
            insight_id,
            outcome=body.outcome,
            option_id=body.option_id,
            option_label=body.option_label,
            snooze_minutes=body.snooze_minutes,
            category=body.category,
            topic=body.topic,
            emit_fn=_emit if has_notice else None,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not result:
        raise HTTPException(404, "No such proactive insight.")
    log.debug("mobile: phone %s recorded %s for insight %s", device.id, body.outcome, insight_id)
    if isinstance(result, dict):
        return _json(result)
    return _json({"ok": True, "insight_id": insight_id, "outcome": body.outcome})


@router.post("/api/mobile/app/lead/voice-note", operation_id="mobile_lead_voice_note")
async def phone_voice_note(
    request: Request,
    device: PairedDevice = Depends(require_device),  # noqa: B008
    sample_rate: int = Query(16_000, ge=8_000, le=48_000),
    language: str = Query("", max_length=8),
) -> JSONResponse:
    """A recorded note (16 kHz int16 mono PCM body) transcribed and sent as text."""
    _require_lead_chat(device)
    if sample_rate != 16_000:
        raise HTTPException(422, "Voice notes need 16 kHz audio.")
    pcm = await request.body()
    if len(pcm) < 3200:
        raise HTTPException(422, "The recording is too short.")
    if len(pcm) > _MAX_VOICE_NOTE_BYTES:
        raise HTTPException(413, "The recording is longer than two minutes.")
    stt = _voice_note_stt()
    if stt is None:
        raise HTTPException(503, "Voice notes need a speech-to-text provider on this computer.")
    try:
        try:
            transcript = await stt.transcribe_pcm(pcm, language=language or None)
        except TypeError:  # a provider from before the keyword: the bare call is the contract
            transcript = await stt.transcribe_pcm(pcm)
    except Exception as exc:  # noqa: BLE001 — the phone shows the reason
        log.warning("mobile: voice note transcription failed: %s", exc)
        raise HTTPException(502, "The recording could not be transcribed.") from exc
    text = str(getattr(transcript, "text", transcript) or "").strip()
    if not text:
        raise HTTPException(422, "Nothing was heard in the recording.")
    from dodaios.agent_chat.lead import lead_session
    from dodaios.agent_chat.send_queue import send_or_queue

    svc = await _async_service(request)
    session = await asyncio.to_thread(lead_session, svc)
    if session is None:
        raise HTTPException(409, "No chat provider is set up yet.")
    turn_id, queue_id = await send_or_queue(svc, session.session_id, text)
    return _json({"text": text, "turn_id": turn_id, "queued": bool(queue_id)})


def _voice_note_stt() -> Any:
    """The dictation lane's recognizer (local first), or ``None`` without voice."""
    try:
        from .dictation_routes import _pipeline, _restore_stt

        return _restore_stt(_pipeline())
    except Exception:  # noqa: BLE001 — a headless host has no recognizer
        return None


# ------------------------------------------------------------------ speak


class SpeakBody(BaseModel):
    text: str = Field(min_length=1, max_length=4_000)
    # The answer's language ("de", "en", ...); "" detects it from the text.
    language: str = Field(default="", max_length=16)


@router.post("/api/mobile/app/speak", operation_id="mobile_speak")
async def phone_speak(
    request: Request,
    body: SpeakBody,
    device: PairedDevice = Depends(require_device),  # noqa: B008
) -> Response:
    """Speak a stretch of text with the person's own voice settings.

    The same engine the desktop's read-aloud button uses: the configured TTS
    provider (crossed to a family that has a key, with its fallback), returned
    as ``audio/wav`` for the phone's speaker.
    """
    _require_lead_chat(device)
    from .provider_routes import ReadAloudBody, tts_read_aloud

    return await tts_read_aloud(
        ReadAloudBody(text=body.text, language=body.language), request
    )


# ------------------------------------------------------------------- push


class SubscriptionBody(BaseModel):
    endpoint: str = Field(min_length=8, max_length=2048)
    keys: dict[str, str]


@router.get("/api/mobile/app/push/key", operation_id="mobile_push_key")
def phone_push_key(
    device: PairedDevice = Depends(require_device),  # noqa: B008
) -> JSONResponse:
    from dodaios.mobile.webpush import get_vapid

    try:
        return _json({"key": get_vapid().public_key_b64url()})
    except Exception as exc:  # noqa: BLE001 — told as unavailable, with the reason logged
        log.warning("mobile: VAPID key unavailable", exc_info=True)
        raise HTTPException(503, "Notifications are not available on this computer.") from exc


@router.put("/api/mobile/app/push/subscription", operation_id="mobile_push_subscribe")
def phone_push_subscribe(
    body: SubscriptionBody, device: PairedDevice = Depends(require_device)  # noqa: B008
) -> JSONResponse:
    """Keep this phone's push subscription (one per device; replaces the previous)."""
    from urllib.parse import urlsplit

    parsed = urlsplit(body.endpoint.strip())
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme != "https"
        or not host
        or parsed.username is not None
        or parsed.password is not None
        or not names_public_host(host)
    ):
        raise HTTPException(422, "A push endpoint must be a public HTTPS address.")
    try:
        subscription = PushSubscription(
            endpoint=body.endpoint,
            p256dh=str(body.keys.get("p256dh") or ""),
            auth=str(body.keys.get("auth") or ""),
        )
    except ValueError as exc:
        raise HTTPException(422, "The push subscription is incomplete.") from exc
    try:
        get_devices().set_push(device.id, subscription)
    except PairingError as exc:
        raise _failure(exc) from exc
    return _json({"subscribed": True})


@router.delete("/api/mobile/app/push/subscription", operation_id="mobile_push_unsubscribe")
def phone_push_unsubscribe(
    device: PairedDevice = Depends(require_device),  # noqa: B008
) -> JSONResponse:
    try:
        get_devices().set_push(device.id, None)
    except PairingError as exc:
        raise _failure(exc) from exc
    return _json({"subscribed": False})


@router.post("/api/mobile/app/push/test", operation_id="mobile_push_test")
async def phone_push_test(
    request: Request, device: PairedDevice = Depends(require_device)  # noqa: B008
) -> JSONResponse:
    """Send one test note to this phone so the person sees push works."""
    from dodaios.mobile.notify import notifier

    current = await asyncio.to_thread(get_devices().authenticate, _bearer(request))
    if current is None or current.push is None:
        raise HTTPException(409, "This phone has no notification subscription yet.")
    result = await notifier().sender.send(
        current.push,
        {
            "title": _assistant_name(request),
            "body": "Notifications reach this phone.",
            "tag": "test",
            "kind": "test",
            "url": "/m/",
        },
    )
    if result == "gone":
        await asyncio.to_thread(get_devices().set_push, device.id, None)
        raise HTTPException(410, "The phone's subscription is gone; turn notifications on again.")
    if result != "sent":
        raise HTTPException(502, "The push service did not accept the note.")
    return _json({"sent": True})


router.include_router(build_extended_router(require_device))


def _native_router() -> APIRouter:
    """The native companion's routes (BL-010); imported here because they use this module."""
    from dodaios.ui.web.native_routes import router as native

    return native


router.include_router(_native_router())

__all__ = ["APP_PREFIX", "MOBILE_INDEX", "lan_addresses", "require_device", "router"]
