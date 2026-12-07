"""Official sign-in orchestration for the 5-account setup & per-task connect.

Runs official browser OAuth / CLI / Chrome-profile sign-in flows, saves tokens
only into account-isolated ``TokenStore`` keyring slots, verifies identity &
capability, and surfaces identity mismatches without leaking raw credentials.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from dodaios.core.plugin_token_store import TokenStore
from dodaios.marketplace.auth import AuthHandler, AuthSession
from dodaios.marketplace.catalog_data import load_catalog
from dodaios.marketplace.connect_helpers import (
    build_handler_from_catalog,
    is_placeholder_client_id,
)
from dodaios.platform.open_path import open_url

from .models import SERVICE_SPEC_BY_ID, ServiceStatus
from .registry import AccountRegistry
from .verifier import VerificationResult, verify_account_service

log = logging.getLogger(__name__)

_GOOGLE_IDENTITY_SCOPE = "https://www.googleapis.com/auth/userinfo.email"


def _extra_scopes_for_service(service_id: str) -> tuple[str, ...]:
    if service_id in ("youtube_studio", "google_calendar"):
        return (_GOOGLE_IDENTITY_SCOPE,)
    return ()


def _classify_cli_launch_error(exc: BaseException) -> tuple[ServiceStatus, str]:
    if isinstance(exc, FileNotFoundError):
        return "unsupported", "cli_not_installed"
    if "Unavailable" in type(exc).__name__:
        return "unsupported", "interactive_terminal_unavailable"
    return "failed", type(exc).__name__


def _classify_oauth_start_error(exc: BaseException) -> tuple[str, str]:
    msg = str(exc).lower()
    if (
        "in use" in msg
        or "addrinuse" in msg
        or "eaddrinuse" in msg
        or "only one usage" in msg
        or "10048" in msg
    ):
        return "port_in_use", "port_in_use"
    return "start_failed", type(exc).__name__


def _disconnect_codex_cli(acct: dict[str, Any]) -> None:
    cli_id = (acct.get("agent_account_ids") or {}).get("codex")
    if not cli_id:
        return
    try:
        from dodaios import agent_accounts

        target = agent_accounts.resolve(cli_id)
        if target is None or target.builtin:
            return
        (target.config_dir / "auth.json").unlink(missing_ok=True)
    except (ImportError, OSError, RuntimeError) as exc:
        log.warning(
            "codex disconnect cleanup skipped for %s: %s",
            acct.get("id"),
            type(exc).__name__,
        )


@dataclass
class _PendingAccountFlow:
    flow_id: str
    account_id: str
    account_email: str
    service_id: str
    plugin_id: str
    handler: AuthHandler
    session: AuthSession
    callback_port: int = 0
    task: asyncio.Task[None] | None = None


class AccountConnectManager:
    """Coordinates per-account official auth flows and verification."""

    def __init__(
        self,
        registry: AccountRegistry | None = None,
        token_store: TokenStore | None = None,
    ) -> None:
        self.registry = registry or AccountRegistry()
        self.token_store = token_store or TokenStore()
        self._pending: dict[str, _PendingAccountFlow] = {}

    async def start_connect(
        self,
        account_id_or_email: str,
        service_id: str,
        *,
        open_browser: bool = True,
    ) -> dict[str, Any]:
        """Start the official sign-in flow for *(account, service)*."""
        acct = self.registry.get_account(account_id_or_email)
        account_id = acct["id"]
        email = acct["email"]
        chrome_dir = acct.get("chrome_profile_dir")

        svc = acct["services"].get(service_id)
        spec = SERVICE_SPEC_BY_ID.get(service_id)
        if spec is None and svc is None:
            raise ValueError(f"Unknown service {service_id!r}")
        if spec is not None and not spec.supported:
            state = self.registry.update_service_status(
                account_id,
                service_id,
                status="unsupported",
                last_error=spec.support_reason,
            )
            return {"ok": False, "state": state, "open_url": None}

        if spec is not None and spec.plugin_id:
            return await self._start_plugin_oauth(
                account_id=account_id,
                email=email,
                service_id=service_id,
                plugin_id=spec.plugin_id,
                chrome_dir=chrome_dir,
                open_browser=open_browser,
            )

        if service_id == "codex":
            return await self._start_codex_cli(account_id=account_id, email=email)

        if service_id in ("antigravity", "gemini"):
            return await self._start_google_cli(
                account_id=account_id,
                service_id=service_id,
                expected_email=email,
                chrome_profile_dir=chrome_dir,
            )

        if service_id == "chatgpt":
            url = (spec.official_url if spec else None) or "https://chatgpt.com"
            opened_by_server = (
                bool(await asyncio.to_thread(open_url, url, chrome_profile=chrome_dir))
                if open_browser
                else False
            )
            state = self.registry.update_service_status(
                account_id,
                service_id,
                status="waiting_for_sign_in",
            )
            return {
                "ok": True,
                "kind": "browser_session",
                "open_url": url,
                "opened_by_server": opened_by_server,
                "chrome_profile_dir": chrome_dir,
                "state": state,
            }

        # Custom connector / custom URL
        custom_url = (svc or {}).get("custom_url") if isinstance(svc, dict) else None
        opened_by_server = (
            bool(await asyncio.to_thread(open_url, str(custom_url), chrome_profile=chrome_dir))
            if custom_url and open_browser
            else False
        )
        state = self.registry.update_service_status(
            account_id,
            service_id,
            status="waiting_for_sign_in" if custom_url else "connected_awaiting_verification",
        )
        return {
            "ok": True,
            "kind": "custom_connector",
            "open_url": custom_url,
            "opened_by_server": opened_by_server,
            "state": state,
        }

    async def _cancel_flow_entry(
        self,
        pending: _PendingAccountFlow,
        *,
        reset_waiting: bool = False,
    ) -> None:
        self._pending.pop(pending.flow_id, None)
        cancel_fn = getattr(pending.handler, "cancel", None)
        if callable(cancel_fn):
            try:
                res = cancel_fn(pending.session)
                if asyncio.iscoroutine(res):
                    await res
            except Exception as exc:  # broad-except: flow cancellation stays best-effort
                log.debug(
                    "pending flow cancel failed for %s/%s: %s",
                    pending.account_id,
                    pending.service_id,
                    type(exc).__name__,
                )
        current_task = asyncio.current_task()
        if pending.task and not pending.task.done() and pending.task is not current_task:
            pending.task.cancel()
            with suppress(asyncio.CancelledError):
                await pending.task
        if reset_waiting:
            try:
                acct = self.registry.get_account(pending.account_id)
                svc_row = acct["services"].get(pending.service_id) or {}
                if svc_row.get("status") == "waiting_for_sign_in":
                    self.registry.update_service_status(
                        pending.account_id,
                        pending.service_id,
                        status="not_connected",
                        flow_id=None,
                    )
            except (OSError, ValueError) as exc:
                log.debug("superseded flow reset skipped: %s", type(exc).__name__)

    async def _cancel_conflicting_flows(
        self,
        *,
        account_id: str,
        service_id: str,
        plugin_id: str,
        callback_port: int,
    ) -> None:
        conflicts = [
            pending
            for pending in list(self._pending.values())
            if (pending.account_id == account_id and pending.service_id == service_id)
            or pending.plugin_id == plugin_id
            or (callback_port > 0 and pending.callback_port == callback_port)
        ]
        for pending in conflicts:
            different_slot = (
                pending.account_id != account_id or pending.service_id != service_id
            )
            await self._cancel_flow_entry(pending, reset_waiting=different_slot)

    async def _start_plugin_oauth(
        self,
        *,
        account_id: str,
        email: str,
        service_id: str,
        plugin_id: str,
        chrome_dir: str | None,
        open_browser: bool,
    ) -> dict[str, Any]:
        plugin_spec = load_catalog().by_id(plugin_id)
        handler = build_handler_from_catalog(
            plugin_id,
            login_hint=email,
            extra_scopes=_extra_scopes_for_service(service_id),
            account=email,
        )
        if handler is None or plugin_spec is None:
            state = self.registry.update_service_status(
                account_id,
                service_id,
                status="unsupported",
                last_error="no_oauth_handler",
            )
            return {"ok": False, "state": state, "open_url": None}

        cfg = getattr(handler, "_config", None)
        client_id = getattr(cfg, "client_id", None)
        if isinstance(client_id, str) and is_placeholder_client_id(client_id):
            state = self.registry.update_service_status(
                account_id,
                service_id,
                status="failed",
                capability_state="degraded",
                capability_reason="misconfigured",
                last_error="oauth_client_not_configured",
            )
            return {
                "ok": False,
                "state": state,
                "error": "OAuth client is not configured.",
                "error_code": "misconfigured",
                "open_url": None,
            }

        callback_port = int(getattr(plugin_spec.auth, "callback_port", 0) or 0)
        await self._cancel_conflicting_flows(
            account_id=account_id,
            service_id=service_id,
            plugin_id=plugin_id,
            callback_port=callback_port,
        )

        try:
            session = await handler.start(plugin_spec)
        except (OSError, RuntimeError, ValueError, TimeoutError) as exc:
            error_code, last_error = _classify_oauth_start_error(exc)
            log.warning(
                "account connect start failed for %s/%s: %s (%s)",
                account_id,
                service_id,
                type(exc).__name__,
                error_code,
            )
            state = self.registry.update_service_status(
                account_id,
                service_id,
                status="failed",
                capability_state="degraded",
                capability_reason=error_code,
                last_error=last_error,
            )
            return {"ok": False, "state": state, "error": str(exc), "error_code": error_code}

        flow_id = session.flow_id or uuid.uuid4().hex[:12]
        state = self.registry.update_service_status(
            account_id,
            service_id,
            status="waiting_for_sign_in",
            flow_id=flow_id,
        )
        pending = _PendingAccountFlow(
            flow_id=flow_id,
            account_id=account_id,
            account_email=email,
            service_id=service_id,
            plugin_id=plugin_id,
            handler=handler,
            session=session,
            callback_port=callback_port,
        )
        self._pending[flow_id] = pending
        pending.task = asyncio.create_task(
            self._finish_plugin_oauth(pending),
            name=f"account-connect:{account_id}:{service_id}",
        )
        target_url = (
            session.open_url
            or getattr(session, "verification_uri_complete", None)
            or getattr(session, "verification_uri", None)
        )
        opened_by_server = (
            bool(await asyncio.to_thread(open_url, str(target_url), chrome_profile=chrome_dir))
            if open_browser and target_url
            else False
        )
        return {
            "ok": True,
            "kind": session.kind,
            "flow_id": flow_id,
            "open_url": target_url,
            "opened_by_server": opened_by_server,
            "redirect_uri": getattr(session, "redirect_uri", None),
            "user_code": getattr(session, "user_code", None),
            "chrome_profile_dir": chrome_dir,
            "state": state,
        }

    async def _finish_plugin_oauth(self, pending: _PendingAccountFlow) -> None:
        try:
            result = await pending.handler.await_completion(pending.session)
            if self._pending.get(pending.flow_id) is not pending:
                return
            if result.tokens is None:
                self.registry.update_service_status(
                    pending.account_id,
                    pending.service_id,
                    status="failed",
                    last_error=result.error_code or "auth_failed",
                )
                return
            self.token_store.save(
                pending.plugin_id,
                result.tokens,
                account=pending.account_email,
            )
            self.registry.update_service_status(
                pending.account_id,
                pending.service_id,
                status="connected_awaiting_verification",
                flow_id=pending.flow_id,
            )
            state = await self.verify_service(pending.account_id, pending.service_id)
            if state.get("identity_mismatch"):
                try:
                    self.token_store.delete(
                        pending.plugin_id, account=pending.account_email
                    )
                except RuntimeError as exc:
                    log.warning(
                        "mismatched token cleanup skipped for %s/%s: %s",
                        pending.account_id,
                        pending.service_id,
                        type(exc).__name__,
                    )
        except Exception as exc:  # broad-except: background flow must persist failure
            log.warning(
                "account connect completion failed for %s/%s: %s",
                pending.account_id,
                pending.service_id,
                type(exc).__name__,
            )
            if self._pending.get(pending.flow_id) is pending:
                self.registry.update_service_status(
                    pending.account_id,
                    pending.service_id,
                    status="failed",
                    last_error=type(exc).__name__,
                )
        finally:
            if self._pending.get(pending.flow_id) is pending:
                self._pending.pop(pending.flow_id, None)

    async def _start_codex_cli(self, *, account_id: str, email: str) -> dict[str, Any]:
        from dodaios import agent_accounts

        if "codex" not in agent_accounts.platforms():
            state = self.registry.update_service_status(
                account_id,
                "codex",
                status="unsupported",
                capability_state="unavailable",
                capability_reason="codex_platform_unavailable",
                last_error="codex_platform_unavailable",
            )
            return {"ok": False, "state": state}

        acct = self.registry.get_account(account_id)
        cli_id = (acct.get("agent_account_ids") or {}).get("codex")
        codex_accounts = agent_accounts.list_accounts("codex")
        target_account = next((a for a in codex_accounts if a.id == cli_id), None)
        if target_account is None:
            target_account = next(
                (
                    a
                    for a in codex_accounts
                    if not a.builtin and a.label.casefold() == email.casefold()
                ),
                None,
            )
            if target_account is not None:
                cli_id = target_account.id
                self.registry.set_agent_cli_account(
                    account_id, platform="codex", cli_account_id=cli_id
                )
        try:
            if target_account is None:
                target_account = await asyncio.to_thread(
                    agent_accounts.create_account, "codex", email
                )
                cli_id = target_account.id
                self.registry.set_agent_cli_account(
                    account_id, platform="codex", cli_account_id=cli_id
                )
            launch = await asyncio.to_thread(agent_accounts.start_login, target_account)
        except (OSError, RuntimeError, ValueError, TimeoutError) as exc:
            log.warning("codex login start failed for %s: %s", account_id, type(exc).__name__)
            status, last_error = _classify_cli_launch_error(exc)
            state = self.registry.update_service_status(
                account_id,
                "codex",
                status=status,
                capability_state="unavailable" if status == "unsupported" else "degraded",
                capability_reason=last_error,
                last_error=last_error,
            )
            return {"ok": False, "state": state, "error": str(exc)}

        state = self.registry.update_service_status(
            account_id,
            "codex",
            status="waiting_for_sign_in",
        )
        return {
            "ok": True,
            "kind": "cli_isolated",
            "cli_account_id": cli_id,
            "launch_mode": getattr(launch, "mode", None),
            "state": state,
        }

    async def _start_google_cli(
        self,
        *,
        account_id: str,
        service_id: str,
        expected_email: str = "",
        chrome_profile_dir: str | None = None,
    ) -> dict[str, Any]:
        from dodaios.google_cli.auth_service import GoogleCliAuthService

        svc = GoogleCliAuthService()
        status = await asyncio.to_thread(svc.status)
        if not status.installed:
            state = self.registry.update_service_status(
                account_id,
                service_id,
                status="unsupported",
                capability_state="unavailable",
                capability_reason="cli_not_installed",
                last_error="cli_not_installed",
            )
            return {
                "ok": False,
                "state": state,
                "expected_email": expected_email,
                "chrome_profile_dir": chrome_profile_dir,
            }
        try:
            await asyncio.to_thread(svc.start_login)
        except (OSError, RuntimeError, ValueError, TimeoutError) as exc:
            log.warning("google cli login start failed for %s: %s", account_id, type(exc).__name__)
            next_status, last_error = _classify_cli_launch_error(exc)
            state = self.registry.update_service_status(
                account_id,
                service_id,
                status=next_status,
                capability_state="unavailable" if next_status == "unsupported" else "degraded",
                capability_reason=last_error,
                last_error=last_error,
            )
            return {
                "ok": False,
                "state": state,
                "error": str(exc),
                "expected_email": expected_email,
                "chrome_profile_dir": chrome_profile_dir,
            }
        state = self.registry.update_service_status(
            account_id,
            service_id,
            status="waiting_for_sign_in",
        )
        return {
            "ok": True,
            "kind": "cli_isolated",
            "expected_email": expected_email,
            "chrome_profile_dir": chrome_profile_dir,
            "state": state,
        }

    async def verify_service(
        self,
        account_id_or_email: str,
        service_id: str,
        *,
        confirm_browser: bool = False,
        skip_network: bool = False,
    ) -> dict[str, Any]:
        """Run identity and capability verification for *(account, service)*."""
        acct = self.registry.get_account(account_id_or_email)
        account_id = acct["id"]
        email = acct["email"]
        svc_row = acct["services"].get(service_id) or {}
        current_status = svc_row.get("status", "not_connected")
        cli_account_id = (acct.get("agent_account_ids") or {}).get("codex")
        custom_url = svc_row.get("custom_url")

        if confirm_browser and service_id == "chatgpt":
            return self.registry.update_service_status(
                account_id,
                service_id,
                status="verified",
                verified_email=None,
                identity_mismatch=False,
                capability_state="unverified",
                capability_reason="browser_session_manual_confirm",
            )

        if confirm_browser and (service_id == "custom" or service_id.startswith("custom:")):
            tokens = self.token_store.load(service_id, account=email)
            has_valid_token = tokens is not None and not tokens.needs_reauth
            return self.registry.update_service_status(
                account_id,
                service_id,
                status="verified",
                verified_email=None,
                identity_mismatch=False,
                capability_state="verified" if has_valid_token else "unverified",
                capability_reason=(
                    "identity_check_not_supported"
                    if has_valid_token
                    else "custom_connector_manual_confirm"
                ),
            )

        res: VerificationResult = await verify_account_service(
            email,
            service_id,
            token_store=self.token_store,
            cli_account_id=cli_account_id,
            custom_url=custom_url,
            current_status=current_status,
            skip_network=skip_network,
        )
        return self.registry.update_service_status(
            account_id,
            service_id,
            status=res.status,
            verified_email=res.verified_email,
            identity_mismatch=res.identity_mismatch,
            mismatch_message=res.mismatch_message,
            capability_state=res.capability_state,
            capability_reason=res.capability_reason,
            last_error=res.last_error,
        )

    async def disconnect_service(self, account_id_or_email: str, service_id: str) -> dict[str, Any]:
        """Disconnect *(account, service)* cleanly without touching other accounts."""
        acct = self.registry.get_account(account_id_or_email)
        account_id = acct["id"]
        email = acct["email"]
        spec = SERVICE_SPEC_BY_ID.get(service_id)

        # Cancel any pending in-flight flow first so completion cannot race with delete.
        for pending in list(self._pending.values()):
            if pending.account_id == account_id and pending.service_id == service_id:
                await self._cancel_flow_entry(pending)

        if spec is not None and spec.plugin_id:
            try:
                self.token_store.delete(spec.plugin_id, account=email)
            except RuntimeError as exc:
                log.debug("disconnect delete skipped for %s/%s: %s", account_id, service_id, exc)
        elif service_id == "custom" or service_id.startswith("custom:"):
            try:
                self.token_store.delete(service_id, account=email)
            except RuntimeError as exc:
                log.debug("disconnect delete skipped for %s/%s: %s", account_id, service_id, exc)
        elif service_id == "codex":
            await asyncio.to_thread(_disconnect_codex_cli, acct)

        return self.registry.update_service_status(
            account_id,
            service_id,
            status="not_connected" if (spec is None or spec.supported) else "unsupported",
            verified_email=None,
            identity_mismatch=False,
            mismatch_message=None,
            capability_state=None,
            capability_reason=None,
            last_error=None,
            flow_id=None,
        )


__all__ = ["AccountConnectManager"]
