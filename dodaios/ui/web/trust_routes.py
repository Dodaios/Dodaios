"""HTTP API of the trust layer (``dodaios/trust``).

* ``GET    /api/trust/rules``                 standing rules: the person's own
                                              (``rules``), the agents' (``agent_rules``),
                                              and the hard limits no rule lifts.
* ``DELETE /api/trust/rules/{rule_id}``       revoke one of the person's rules.
* ``DELETE /api/trust/agent-rules/{agent_id}``  ``?pattern=`` drop one agent rule.
* ``GET    /api/trust/undo``                  the undo ledger (recent entries).
* ``POST   /api/trust/undo/{undo_id}``        run the inverse of one action.
* ``GET    /api/trust/audit``                 every gateway action, newest first
                                              (``day``, ``tool``, ``origin``, ``outcome``,
                                              ``limit``, ``before``); read-only by design.
* ``GET    /api/trust/audit/export``          ``?format=csv|json`` plus the same filters.
* ``GET    /api/trust/calibration``           how well the lead's stated confidence matched
                                              what happened (``weeks``): Brier score and a
                                              reliability table, overall, per tool class,
                                              per seat and per week.
* ``GET    /api/trust/asking``                value-of-information asking (``weeks``): cards shown,
                                              answered from memory, acted on an assumption, and the
                                              needless / should-have-asked rates.
* ``GET    /api/trust/receipts/{id}``         the receipt of one action.
* ``GET    /api/trust/privacy``               what the assistant knows and where it goes.
* ``GET    /api/trust/recipients``            who has been written to from here.
* ``DELETE /api/trust/recipients``            ``?recipient=`` forget one.
* ``GET    /api/trust/stop-holds``            the owner's stops in force.
* ``POST   /api/trust/stop-everything``       halt all work and hold it halted.
* ``POST   /api/trust/resume-everything``     lift the stop on everything.
* ``DELETE /api/trust/stop-holds``            ``?kind=&ref=`` lift one stop.

Sync handlers are plain ``def`` so FastAPI runs them off the event loop; the
two that reach the roster or the tool executor await.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from dodaios.core.config import unreadable_credential_file
from dodaios.trust.audit import audit_log
from dodaios.trust.hard_limits import HARD_LIMITS
from dodaios.trust.recipients import known_recipients
from dodaios.trust.rules import trust_rules
from dodaios.trust.undo import undo_ledger
from dodaios.ui.web.private_validation import PrivateValidationRoute

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/trust", tags=["trust"], route_class=PrivateValidationRoute)


# ------------------------------------------------------------ rules


async def _agent_rules() -> list[dict[str, Any]]:
    """Every society agent's ``always_allow`` rule as one row."""
    try:
        from dodaios.society.approvals import rule_text
        from dodaios.society.runtime import current_runtime
    except Exception:  # noqa: BLE001 — no society, no agent rules
        log.debug("trust rules: society unavailable", exc_info=True)
        return []
    rt = current_runtime()
    if rt is None:
        return []
    rows: list[dict[str, Any]] = []
    try:
        agents = await rt.roster.list()
    except Exception:  # noqa: BLE001 — a roster that cannot be read lists nothing
        log.warning("trust rules: roster unavailable", exc_info=True)
        return []
    for agent in agents:
        rules = getattr(agent, "approval_rules", None) or {}
        for pattern in rules.get("always_allow", []) or []:
            parts = str(pattern).split(":")
            app = parts[1] if len(parts) > 1 else parts[0]
            verb = parts[2] if len(parts) > 2 and parts[2] != "*" else ""
            rows.append(
                {
                    "agent_id": agent.agent_id,
                    "agent": getattr(agent, "title", "") or agent.agent_id,
                    "pattern": str(pattern),
                    "app": app,
                    "verb": verb,
                    "label": rule_text("always_allow", app, verb),
                }
            )
    return rows


@router.get("/rules")
async def list_rules() -> dict[str, Any]:
    return {
        "rules": trust_rules().items(),
        "agent_rules": await _agent_rules(),
        "hard_limits": list(HARD_LIMITS),
    }


async def _chat_service(request: Request) -> Any | None:
    """The chat service, built if no chat was opened yet: chats keep their rules on disk."""
    from dodaios.ui.web.agent_chat_routes.helpers import _async_service

    try:
        svc = await _async_service(request)
    except HTTPException as exc:  # no chat service in this app: no chat to tell
        log.debug("trust rules: no chat service (%s)", exc.detail)
        return None
    return svc if hasattr(svc, "forget_standing_rule") else None


@router.delete("/rules/{rule_id}", summary="Take back an always-allow rule")
async def revoke_rule(rule_id: str, request: Request) -> dict[str, Any]:
    rule = await asyncio.to_thread(trust_rules().revoke, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="no such rule")
    svc = await _chat_service(request)
    if svc is not None:
        try:
            await asyncio.to_thread(svc.forget_standing_rule, rule)
        except Exception:  # noqa: BLE001 — the stored rule is gone either way
            log.warning("trust rules: the chat could not forget %s", rule_id, exc_info=True)
    return {"ok": True, "rule": rule}


@router.delete("/agent-rules/{agent_id}", summary="Take back an agent's always-allow rule")
async def revoke_agent_rule(
    agent_id: str, pattern: str = Query(min_length=1, max_length=200)
) -> dict[str, Any]:
    from dodaios.society.runtime import current_runtime

    rt = current_runtime()
    if rt is None:
        raise HTTPException(status_code=503, detail="the society is not running")
    agent = await rt.roster.resolve(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="no such agent")
    rules = {
        "require_approval": list(agent.approval_rules.get("require_approval", [])),
        "always_allow": [p for p in agent.approval_rules.get("always_allow", []) if p != pattern],
    }
    if rules["always_allow"] == list(agent.approval_rules.get("always_allow", [])):
        raise HTTPException(status_code=404, detail="no such rule on this agent")
    updated = await rt.roster.update(agent.agent_id, {"approval_rules": rules})
    rt.cache_agent(updated)
    return {"ok": True, "agent_id": agent.agent_id, "pattern": pattern}


# ------------------------------------------------------------ undo


async def _run_inverse(tool_name: str, args: dict[str, Any], entry: dict[str, Any]) -> Any:
    """Run an inverse through the live tool executor (audited like any call)."""
    from dodaios.core.protocols import SupervisorToolRequest
    from dodaios.core.runtime_refs import get_supervisor_tool_gateway

    gateway = get_supervisor_tool_gateway()
    if gateway is None:
        raise RuntimeError("the tools are not ready yet")
    request = SupervisorToolRequest(
        trace_id=uuid.uuid4(),
        origin="trust-undo",
        user_utterance="",
        rationale=f"undo: {entry.get('label') or entry.get('tool')}",
        config_snapshot={
            "undo_of": entry.get("id"),
            # An undo must not wait for a card: its inverses are reversible,
            # unprompted actions; one that would ask fails fast and says so.
            "approval_surface": "unattended",
        },
    )
    return await gateway.execute(tool_name, args, request)


@router.get("/undo")
def list_undo() -> dict[str, Any]:
    return {"entries": undo_ledger().items()}


@router.post("/undo/{undo_id}", summary="Undo an action from the undo list")
async def run_undo(undo_id: str) -> dict[str, Any]:
    ledger = undo_ledger()
    if ledger.get(undo_id) is None:
        raise HTTPException(status_code=404, detail="nothing to undo under that id")
    if getattr(ledger, "_runner", None) is None:
        ledger.set_runner(_run_inverse)
    entry = await ledger.undo(undo_id)
    return {"ok": entry.get("state") == "undone", "entry": entry}


# ------------------------------------------------------------ audit
# Read-only on purpose: the log is written by the tool executor alone, and no
# route here (or tool anywhere) edits or deletes a row.


@router.get("/audit")
def list_audit(
    day: str = Query("", max_length=10),
    tool: str = Query("", max_length=200),
    origin: str = Query("", max_length=20),
    outcome: str = Query("", max_length=30),
    limit: int = Query(200, ge=1, le=5000),
    before: int = Query(0, ge=0),
) -> dict[str, Any]:
    log_ = audit_log()
    page = log_.query(
        day=day, tool=tool, origin=origin, outcome=outcome, limit=limit, before_seq=before
    )
    return {**page, **log_.facets(), "chain": log_.verify()}


@router.get("/audit/export")
def export_audit(
    format: str = Query("json", pattern="^(csv|json)$"),  # noqa: A002 — the query name is the API
    day: str = Query("", max_length=10),
    tool: str = Query("", max_length=200),
    origin: str = Query("", max_length=20),
    outcome: str = Query("", max_length=30),
) -> Response:
    media, body = audit_log().export(format, day=day, tool=tool, origin=origin, outcome=outcome)
    return Response(
        content=body,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="dodaios-audit.{format}"'},
    )


@router.get("/calibration")
def calibration(weeks: int = Query(default=26, ge=1, le=520)) -> dict[str, Any]:
    from dodaios.trust.calibration import audit_report

    since = int((time.time() - weeks * 7 * 86400) * 1000)
    return audit_report(audit_log(), since)


@router.get("/asking")
def asking(weeks: int = Query(default=26, ge=1, le=520)) -> dict[str, Any]:
    from pathlib import Path

    from dodaios.core.config import DATA_DIR
    from dodaios.evals.agent_score.asking import ask_report
    from dodaios.evals.agent_score.turns import read_lead_turns
    from dodaios.trust.ask_log import ask_log

    since = int((time.time() - weeks * 7 * 86400) * 1000)
    turns = read_lead_turns(Path(DATA_DIR) / "agent_chat.db", since)
    return ask_report(ask_log().rows(since), turns)


@router.get("/receipts/{receipt_id}")
def get_receipt(receipt_id: str) -> dict[str, Any]:
    row = audit_log().get(receipt_id)
    if row is None or not row.get("receipt"):
        raise HTTPException(status_code=404, detail="no receipt under that id")
    return {"receipt": row["receipt"], "action": {k: v for k, v in row.items() if k != "receipt"}}


# ------------------------------------------------------------ privacy


@router.get("/privacy")
def privacy_overview(request: Request) -> dict[str, Any]:
    from dodaios.trust.privacy import overview

    cfg = getattr(request.app.state, "cfg", None) or getattr(request.app.state, "config", None)
    return overview(cfg)


@router.get("/recipients")
def list_recipients() -> dict[str, Any]:
    return {"recipients": known_recipients().items()}


@router.delete("/recipients", summary="Forget a known recipient, so a message to them asks again")
def forget_recipient(recipient: str = Query(min_length=1, max_length=320)) -> dict[str, Any]:
    if not known_recipients().forget(recipient):
        raise HTTPException(status_code=404, detail="not a known recipient")
    return {"ok": True}


# ------------------------------------------------------------ stop holds


@router.get("/stop-holds")
def list_stop_holds() -> dict[str, Any]:
    from dodaios.safety.stop_hold import stop_holds

    holds = stop_holds().items()
    return {
        "holds": [h.to_dict() for h in holds],
        "everything": any(h.kind == "everything" for h in holds),
    }


@router.post(
    "/stop-everything",
    summary="Stop everything the app is doing until the person resumes it",
)
async def stop_all(request: Request, reason: str = Query("", max_length=300)) -> dict[str, Any]:
    from dodaios.orchestrator.jobs import get_ledger
    from dodaios.safety.stop_everything import stop_everything

    state = request.app.state
    report = await stop_everything(
        chat_service=_lead_service_from(state),
        scheduler=getattr(state, "task_scheduler", None),
        ledger=get_ledger(),
        bus=getattr(state, "bus", None),
        reason=reason or "Stopped from the desk",
        source="desk",
    )
    return {"ok": not report.errors, "report": report.to_dict(), "message": report.message()}


# No tool of the assistant reaches the next two (``route_classes.LIFTS_A_STOP``).
@router.post("/resume-everything")
async def resume_all(request: Request) -> dict[str, Any]:
    from dodaios.safety.stop_everything import resume_everything

    report = await resume_everything(
        scheduler=getattr(request.app.state, "task_scheduler", None), source="desk"
    )
    return {"ok": not report.errors, "was_held": report.was_held, "message": report.message()}


@router.delete("/stop-holds")
def lift_stop_hold(
    kind: str = Query(min_length=1, max_length=20),
    ref: str = Query("", max_length=200),
) -> dict[str, Any]:
    """The owner lifts one hold (the routine itself stays paused until resumed)."""
    from dodaios.safety.stop_hold import stop_holds

    try:
        lifted = stop_holds().release(kind, ref)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if lifted is None:
        raise HTTPException(status_code=404, detail="no such stop")
    return {"ok": True, "hold": lifted.to_dict()}


def _lead_service_from(state: Any) -> Any:
    try:
        from .agent_chat_routes import _service_from_state

        return _service_from_state(state)
    except Exception:  # noqa: BLE001 — no chat service: routines and jobs are still stopped
        log.warning("stop everything: chat service unavailable", exc_info=True)
        return None


# ------------------------------------------------------------ credentials
#
# The Credentials section (dodaios/credential_broker): handles never values, the
# backend's state, the per-site always-rules. Every write is the owner's, at the app's
# window (``route_classes.AT_THE_WINDOW``): an agent with the control key gets no answer.


class BackendBody(BaseModel):
    name: str = Field(min_length=1, max_length=40)


class SessionBody(BaseModel):
    backend: str = Field(min_length=1, max_length=40)
    #: The owner's own unlock key (``bw unlock --raw``): never a master password.
    key: str = Field(default="", max_length=512)


class OtpMailBody(BaseModel):
    on: bool


def _broker() -> Any:
    from dodaios.credential_broker import broker_for
    from dodaios.society.runtime import current_runtime

    rt = current_runtime()
    if rt is None:
        raise HTTPException(status_code=503, detail="the credential store is not running")
    return broker_for(rt.data_dir), rt


@router.get("/credentials")
async def credentials_overview() -> dict[str, Any]:
    from dodaios.credential_broker import BackendError

    broker, rt = _broker()
    agents = {a.agent_id: str(getattr(a, "name", "") or a.agent_id) for a in await rt.roster.list()}
    handles: list[dict[str, Any]] = []
    error = error_code = ""
    try:
        if broker.active_name() == "local":
            for agent_id, name in agents.items():
                for info in await asyncio.to_thread(broker.backend().list_handles, agent_id):
                    handles.append({**info.to_dict(), "agent_id": agent_id, "agent": name})
        else:
            for info in await broker.handles(""):
                handles.append({**info.to_dict(), "agent_id": "", "agent": ""})
    except BackendError:
        # Details stay in the server log; the panel gets a stable code and a plain message.
        log.warning("credentials: the backend could not be read", exc_info=True)
        error_code = "backend_unavailable"
        error = "The password manager could not be read. Check that it is unlocked."
    rules = [{**r, "agent": agents.get(r["agent_id"], r["agent_id"])} for r in broker.rules.items()]
    return {
        "backend": broker.active_name(),
        "backends": await broker.statuses(),
        "handles": handles,
        "rules": rules,
        "error": error,
        "error_code": error_code,
    }


_NOT_SAVED = "The change could not be saved and does not apply. Try again."


@router.put("/credentials/backend", openapi_extra={"x-jarvis-dangerous": True})
def credentials_set_backend(body: BackendBody) -> dict[str, Any]:
    broker, _ = _broker()
    try:
        broker.set_backend(body.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=503, detail=_NOT_SAVED) from exc
    return {"ok": True, "backend": broker.active_name()}


@router.put("/credentials/session", openapi_extra={"x-jarvis-dangerous": True})
def credentials_set_session(body: SessionBody) -> dict[str, Any]:
    broker, _ = _broker()
    if not broker.set_session(body.backend, body.key):
        raise HTTPException(status_code=400, detail="this backend needs no session key")
    return {"ok": True}


@router.delete("/credentials/rules/{rule_id}", openapi_extra={"x-jarvis-dangerous": True})
def credentials_revoke_rule(rule_id: str) -> dict[str, Any]:
    broker, _ = _broker()
    try:
        rule = broker.rules.revoke(rule_id)
    except OSError as exc:
        raise HTTPException(status_code=503, detail=_NOT_SAVED) from exc
    if rule is None:
        raise HTTPException(status_code=404, detail="no such rule")
    return {"ok": True, "rule": rule}


@router.put("/credentials/rules/{rule_id}/otp-mail", openapi_extra={"x-jarvis-dangerous": True})
def credentials_otp_mail(rule_id: str, body: OtpMailBody) -> dict[str, Any]:
    broker, _ = _broker()
    try:
        known = broker.rules.set_otp_from_mail(rule_id, body.on)
    except OSError as exc:
        raise HTTPException(status_code=503, detail=_NOT_SAVED) from exc
    if not known:
        raise HTTPException(status_code=404, detail="no such rule")
    return {"ok": True}



# ------------------------------------------------------------------ vault
#
# The owner's own vault: every secret they give the assistant (API keys, tokens,
# client IDs and secrets, passwords, connection strings …) and their website
# logins. It is the lead's vault (dodaios/society/credentials.py): the secure
# field in the lead's chat stores into it, and the lead uses a secret by its
# name inside run_shell. Names, kinds and notes come back here; a value never
# does, to the page or anyone else. Every write is the owner's, as above.


class VaultSecretBody(BaseModel):
    value: str = Field(min_length=1, max_length=16_384)
    label: str = Field(default="", max_length=120)
    kind: str = Field(default="other", max_length=32)
    note: str = Field(default="", max_length=300)


class VaultLoginBody(BaseModel):
    label: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=1, max_length=300)
    username: str = Field(min_length=1, max_length=1024)
    password: str = Field(min_length=1, max_length=1024)


def _owner_vault() -> tuple[Any, str]:
    from dodaios.society.credentials import current_vault
    from dodaios.society.roster import LEAD_AGENT_ID

    vault = current_vault()
    if vault is None:
        raise HTTPException(status_code=503, detail="the vault is not running yet")
    return vault, LEAD_AGENT_ID


def _vault_refusal(exc: Exception) -> HTTPException:
    # A CredentialError's message is written for the owner and never holds the value.
    from dodaios.society.credentials import CredentialError

    if isinstance(exc, CredentialError):
        status = 503 if exc.code == "storage_failed" else 400
        return HTTPException(status_code=status, detail=str(exc))
    return HTTPException(status_code=400, detail="invalid entry")


@router.get("/vault")
async def vault_overview() -> dict[str, Any]:
    from dodaios.society.credentials import SECRET_KINDS, only_front_page

    vault, owner = _owner_vault()
    secrets = await asyncio.to_thread(vault.list, owner)
    logins = await asyncio.to_thread(vault.list_logins, owner)
    stored = await asyncio.to_thread(vault.values, owner)
    return {
        "secrets": [{**row.to_dict(), "present": row.env in stored} for row in secrets],
        "logins": [
            {
                **row.to_dict(),
                "present": vault.has_login(owner, row.key),
                "front_page_only": only_front_page(row.url),
            }
            for row in logins
        ],
        "kinds": list(SECRET_KINDS),
    }


@router.put("/vault/secrets/{env}", openapi_extra={"x-jarvis-dangerous": True})
async def vault_store_secret(env: str, body: VaultSecretBody) -> dict[str, Any]:
    from dodaios.society.credentials import CredentialError, validate_token

    vault, owner = _owner_vault()
    try:
        await validate_token(env, body.value, label=body.label)
        info = await asyncio.to_thread(
            vault.store, owner, env, body.value, label=body.label, kind=body.kind,
            note=body.note,
        )
    except (CredentialError, ValueError) as exc:
        raise _vault_refusal(exc) from None
    return {"ok": True, "secret": info.to_dict()}


@router.delete("/vault/secrets/{env}", openapi_extra={"x-jarvis-dangerous": True})
async def vault_delete_secret(env: str) -> dict[str, Any]:
    from dodaios.society.credentials import CredentialError

    vault, owner = _owner_vault()
    try:
        deleted = await asyncio.to_thread(vault.delete, owner, env)
    except CredentialError as exc:
        raise _vault_refusal(exc) from None
    if not deleted:
        raise HTTPException(status_code=404, detail="no such secret")
    return {"ok": True, "unreadable_copy": unreadable_credential_file()}


@router.put("/vault/logins", openapi_extra={"x-jarvis-dangerous": True})
async def vault_store_login(body: VaultLoginBody) -> dict[str, Any]:
    from dodaios.society.credentials import CredentialError, login_key, sign_in_page

    vault, owner = _owner_vault()
    try:
        sign_in_page(body.url)
        info = await asyncio.to_thread(
            vault.store_login, owner, login_key(body.label), body.username, body.password,
            url=body.url, label=body.label,
        )
    except (CredentialError, ValueError) as exc:
        raise _vault_refusal(exc) from None
    return {"ok": True, "login": info.to_dict()}


@router.delete("/vault/logins/{key}", openapi_extra={"x-jarvis-dangerous": True})
async def vault_delete_login(key: str) -> dict[str, Any]:
    from dodaios.society.credentials import CredentialError

    vault, owner = _owner_vault()
    try:
        deleted = await asyncio.to_thread(vault.delete_login, owner, key)
    except CredentialError as exc:
        raise _vault_refusal(exc) from None
    if not deleted:
        raise HTTPException(status_code=404, detail="no such login")
    return {"ok": True, "unreadable_copy": unreadable_credential_file()}


__all__ = ["router"]
