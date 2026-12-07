"""Credential requests that park a turn until the person connects."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from dodaios.agent_chat import service as _s
from dodaios.agent_chat.credential_requests import (
    CREDENTIAL_TIMEOUT_S,
    CredentialRequests,
    CredentialSpec,
)

if TYPE_CHECKING:
    from dodaios.agent_chat.service_parts._host_state import AgentChatHostState as _HostBase
else:
    _HostBase = object


class CredentialsMixin(_HostBase):
    """Credential requests that park a turn until the person connects."""

    # ------------------------------------------------------------ credentials

    @staticmethod
    def _restore_credential_save(
        session_id: str, spec: CredentialSpec, owner: str | None = None
    ) -> Callable | None:
        """Rebuild only a Society field's save callback, never a stored secret.

        ``owner`` is the vault of a chat that is no society seat's: the lead's
        own chat keeps the owner's secrets (``_vault_owner``).
        """
        from dodaios.agent_chat.credential_requests import CLI, LOGIN, PLUGIN
        from dodaios.society.credentials import (
            login_key,
            login_site,
            save_requested_credential,
            save_requested_login,
            validate_env_name,
        )
        from dodaios.society.surface import agent_id_of

        if spec.kind in (PLUGIN, CLI):
            # A Connect card stores nothing for an agent, so every chat that
            # showed one gets it back: the lead's chat and a coding thread too.
            from dodaios.society.connect_tool import connect_save

            return connect_save(spec.kind, spec.env, expected_account=spec.account_email)
        agent_id = agent_id_of(session_id) or owner
        if agent_id is None:
            return None
        try:
            if spec.kind == LOGIN:
                login_key(spec.env)
                login_site(spec.url)
            else:
                validate_env_name(spec.env)
        except ValueError:
            _s.log.warning("agent chat: ignored invalid stored credential field metadata")
            return None

        async def save(value: str) -> None:
            if spec.kind == LOGIN:
                await save_requested_login(
                    agent_id, spec.env, value, url=spec.url, label=spec.label
                )
            else:
                await save_requested_credential(
                    agent_id,
                    spec.env,
                    value,
                    label=spec.label,
                    kind=spec.secret_kind,
                    note=spec.description or None,
                )

        return save

    def _running_turn_id(self, session_id: str) -> str | None:
        run = self._running.get(session_id)
        if run is None or run.task is None or run.task.done():
            return None
        return run.turn_id

    async def open_credential_request(
        self,
        session_id: str,
        spec: CredentialSpec,
        save: Callable[[str], Any],
        *,
        asker: str = "",
        timeout_s: float = CREDENTIAL_TIMEOUT_S,
        renew: bool = False,
    ) -> str:
        """Show a secure credential field in the running turn; returns its request id.

        ``save`` receives the pasted value and is its only destination. Raises
        ``RuntimeError`` without a running turn and ``TooManyCredentialRequests``
        once the turn used its cards. ``renew`` shows a field an earlier turn
        left open again in this one.
        """
        return await self._credentials.open(
            session_id, spec, save, asker=asker, timeout_s=timeout_s, renew=renew
        )

    async def wait_credential_request(
        self, session_id: str, request_id: str, timeout_s: float | None = None
    ) -> str | None:
        """``saved`` or ``declined``, or ``None`` while the field remains open."""
        return await self._credentials.wait(session_id, request_id, timeout_s)

    def credential_request_spec(self, session_id: str, request_id: str) -> CredentialSpec:
        return self._credentials.spec(session_id, request_id)

    async def restore_credential_requests(self, session_id: str) -> None:
        await self._credentials.restore(session_id)

    async def submit_credential(self, session_id: str, request_id: str, value: str) -> bool:
        """The person's pasted value; ``ValueError`` when the vault refuses it."""
        import asyncio

        if self.store.get_session(session_id) is None:
            return False
        await self._credentials.restore(session_id)
        was_open = request_id in self._credentials.pending(session_id)
        try:
            saved = await self._credentials.submit(session_id, request_id, value)
        except asyncio.CancelledError:
            if was_open:
                active_save = getattr(self._credentials, "active_save", None)
                saving = active_save(session_id, request_id) if callable(active_save) else None
                if saving is not None and not saving.done():
                    def _on_detached_save(task: asyncio.Task[bool]) -> None:
                        if (
                            not task.cancelled()
                            and task.exception() is None
                            and task.result() is True
                        ):
                            self._finalize_connect_submit(session_id, request_id, value)

                    saving.add_done_callback(_on_detached_save)
            raise
        if saved and was_open:
            self._finalize_connect_submit(session_id, request_id, value)
        return saved

    def _finalize_connect_submit(
        self, session_id: str, request_id: str, value: str
    ) -> None:
        self._remember_submitted_account(session_id, request_id, value)
        self._continue_after_connect(session_id, request_id)

    def _remember_submitted_account(
        self, session_id: str, request_id: str, value: str
    ) -> None:
        import json

        from dodaios.agent_chat.credential_requests import CLI, PLUGIN

        try:
            spec = self._credentials.spec(session_id, request_id)
        except KeyError:  # the field was forgotten with its chat
            _s.log.debug("connect resume: field %s missing while remembering account", request_id)
            return
        if spec.kind not in (PLUGIN, CLI):
            return
        raw = str(value or "").strip()
        if not raw.startswith("{"):
            return
        try:
            parsed = json.loads(raw)
        except ValueError:
            _s.log.debug("connect resume: ignored non-JSON connect value")
            return
        if isinstance(parsed, dict) and parsed.get("account_email"):
            chosen_email = str(parsed["account_email"]).strip()
            accounts = getattr(self, "_submitted_account_emails", None)
            if not isinstance(accounts, dict):
                accounts = {}
                self._submitted_account_emails = accounts
            accounts[(session_id, request_id)] = chosen_email
            from dodaios.accounts import remember_session_account

            remember_session_account(session_id, chosen_email)

    def _continue_after_connect(self, session_id: str, request_id: str) -> None:
        """A Connect card that just reported its connection continues its request."""
        from dodaios.agent_chat.credential_requests import CLI, PLUGIN

        try:
            spec = self._credentials.spec(session_id, request_id)
            turn_id = self._credentials.turn_of(session_id, request_id)
        except KeyError:  # the field was forgotten with its chat
            return
        if spec.kind not in (PLUGIN, CLI):
            return
        accounts = getattr(self, "_submitted_account_emails", None)
        account_email = (
            accounts.pop((session_id, request_id), "")
            if isinstance(accounts, dict)
            else ""
        ) or spec.account_email
        resume = getattr(self, "_connect_resume", None)
        if resume is None:
            from dodaios.agent_chat.connect_resume import ConnectResume

            resume = self._connect_resume = ConnectResume(self)
        resume.connected(
            session_id,
            turn_id,
            spec.label,
            request_id=request_id,
            account_email=account_email,
            task_context=spec.task_context,
        )

    async def decline_credential(self, session_id: str, request_id: str) -> bool:
        if self.store.get_session(session_id) is None:
            return False
        accounts = getattr(self, "_submitted_account_emails", None)
        if isinstance(accounts, dict):
            accounts.pop((session_id, request_id), None)
        return await self._credentials.decline(session_id, request_id)

    async def discard_credential_requests(self, session_id: str) -> None:
        accounts = getattr(self, "_submitted_account_emails", None)
        if isinstance(accounts, dict):
            for key in [k for k in accounts if k[0] == session_id]:
                accounts.pop(key, None)
        await self._credentials.discard_session(session_id)

    def pending_credential_requests(self, session_id: str) -> list[str]:
        credentials: CredentialRequests | None = getattr(self, "_credentials", None)
        return credentials.pending(session_id) if credentials is not None else []
