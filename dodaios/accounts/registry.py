"""Persistent 5-account registry, Chrome profile binding, and agent isolation.

Stores ONLY non-secret metadata (emails, Chrome profile directory/name, service
statuses, custom service names/URLs, and agent-to-account bindings) under
``<DATA_DIR>/accounts/registry.json``. Never stores tokens, cookies, or passwords.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from dodaios.platform.chromium_profile import (
    discover_chrome_profiles,
    is_profile_dir,
    resolve_chrome_profile_directory,
)

from .models import (
    ACCOUNT_SERVICES,
    APPROVED_ACCOUNT_EMAILS,
    SERVICE_SPEC_BY_ID,
    SERVICE_STATUSES,
    AccountServiceState,
    ApprovedAccountRecord,
    ServiceStatus,
    account_id_for_email,
    normalize_email,
    resolve_approved_email,
)

log = logging.getLogger(__name__)

_REGISTRY_REL = Path("accounts") / "registry.json"


def _default_registry_path() -> Path:
    from dodaios.core.config import DATA_DIR

    return DATA_DIR / _REGISTRY_REL


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _default_services(email: str) -> dict[str, AccountServiceState]:
    return {
        spec.id: AccountServiceState(
            service_id=spec.id,
            label=spec.label,
            connection_method=spec.connection_method,
            status="not_connected" if spec.supported else "unsupported",
            expected_email=email,
            supported=spec.supported,
            support_reason=spec.support_reason,
        )
        for spec in ACCOUNT_SERVICES
    }


def _default_display_name(email: str) -> str:
    local = email.split("@", 1)[0]
    return local.replace(".", " ").replace("_", " ").title()


@dataclass(frozen=True, slots=True)
class AgentAccountContext:
    """Isolated runtime context resolved for an agent or workflow."""

    agent_id: str
    account_id: str | None
    account_email: str | None
    chrome_profile_dir: str | None
    agent_account_ids: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "account_id": self.account_id,
            "account_email": self.account_email,
            "chrome_profile_dir": self.chrome_profile_dir,
            "agent_account_ids": dict(self.agent_account_ids),
        }


@dataclass(frozen=True, slots=True)
class VoiceAccountContext:
    """Isolated non-secret runtime context resolved for voice calls."""

    account_id: str | None
    account_email: str | None
    chrome_profile_dir: str | None
    chrome_profile_name: str | None
    agent_account_ids: dict[str, str]
    google_service_id: str | None = None
    google_service_status: str | None = None
    verified_email: str | None = None
    identity_mismatch: bool = False
    mismatch_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "account_id": self.account_id,
            "account_email": self.account_email,
            "chrome_profile_dir": self.chrome_profile_dir,
            "chrome_profile_name": self.chrome_profile_name,
            "agent_account_ids": dict(self.agent_account_ids),
            "google_service_id": self.google_service_id,
            "google_service_status": self.google_service_status,
            "verified_email": self.verified_email,
            "identity_mismatch": self.identity_mismatch,
            "mismatch_message": self.mismatch_message,
        }


@dataclass(frozen=True, slots=True)
class ChatAccountContext:
    """Isolated non-secret runtime context resolved for a chat or voice session."""

    session_id: str
    account_id: str | None
    account_email: str | None
    chrome_profile_dir: str | None
    chrome_profile_name: str | None
    agent_account_ids: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "account_id": self.account_id,
            "account_email": self.account_email,
            "chrome_profile_dir": self.chrome_profile_dir,
            "chrome_profile_name": self.chrome_profile_name,
            "agent_account_ids": dict(self.agent_account_ids),
        }


class AccountRegistry:
    """Thread-safe registry of the 5 approved accounts and their service states."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = Path(path) if path is not None else _default_registry_path()
        self._lock = threading.Lock()
        self._accounts: dict[str, ApprovedAccountRecord] | None = None
        self._agent_bindings: dict[str, str] = {}
        self._voice_account_id: str | None = None
        self._chat_bindings: dict[str, str] = {}

    def _read_raw_registry(self) -> dict[str, Any]:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except FileNotFoundError:  # fresh install: no registry file persisted yet
            return {}
        except (OSError, ValueError) as exc:
            log.warning(
                "accounts registry unreadable (%s); starting with clean defaults",
                type(exc).__name__,
            )
            return {}

    @staticmethod
    def _build_services_map(email: str, stored_svcs: Any) -> dict[str, AccountServiceState]:
        services = _default_services(email)
        if not isinstance(stored_svcs, dict):
            return services
        for sid, sdata in stored_svcs.items():
            if not isinstance(sdata, dict):
                continue
            state = AccountServiceState.from_dict(sdata, expected_email=email)
            state.expected_email = email
            spec = SERVICE_SPEC_BY_ID.get(sid)
            if spec is not None:
                state.label = spec.label
                state.connection_method = spec.connection_method
                state.supported = spec.supported
                state.support_reason = spec.support_reason
            services[sid] = state
        return services

    @staticmethod
    def _parse_custom_services(raw_list: Any) -> list[dict[str, str]]:
        if not isinstance(raw_list, list):
            return []
        out: list[dict[str, str]] = []
        for item in raw_list:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            out.append({
                "id": str(item.get("id") or ""),
                "label": str(item.get("label") or ""),
                "url": str(item.get("url") or ""),
                "method": str(item.get("method") or "custom_connector"),
            })
        return out

    @staticmethod
    def _parse_agent_account_ids(raw_map: Any) -> dict[str, str]:
        if not isinstance(raw_map, dict):
            return {}
        return {
            str(k): str(v)
            for k, v in raw_map.items()
            if isinstance(k, str) and isinstance(v, str)
        }

    @classmethod
    def _build_account_record(
        cls, email: str, stored_accounts: Mapping[str, Any]
    ) -> ApprovedAccountRecord:
        acct_id = account_id_for_email(email)
        raw_row = stored_accounts.get(acct_id) or stored_accounts.get(email)
        row = raw_row if isinstance(raw_row, dict) else {}
        services = cls._build_services_map(email, row.get("services"))
        raw_selected = row.get("selected_services")
        selected_services = (
            [str(s) for s in raw_selected if isinstance(s, str) and s]
            if isinstance(raw_selected, list)
            else []
        ) or ["gmail", "google_drive", "google_calendar"]
        chrome_dir = row.get("chrome_profile_dir")
        return ApprovedAccountRecord(
            id=acct_id,
            email=email,
            display_name=str(row.get("display_name") or _default_display_name(email)),
            selected=bool(row.get("selected", False)),
            chrome_profile_dir=chrome_dir if is_profile_dir(chrome_dir) else None,
            chrome_profile_name=str(row.get("chrome_profile_name") or "") or None,
            character_id=str(row.get("character_id") or "") or None,
            voice_bound=bool(row.get("voice_bound", False)),
            agent_account_ids=cls._parse_agent_account_ids(row.get("agent_account_ids")),
            selected_services=selected_services,
            services=services,
            custom_services=cls._parse_custom_services(row.get("custom_services")),
        )

    @staticmethod
    def _load_agent_bindings(
        raw: Mapping[str, Any], accounts: Mapping[str, ApprovedAccountRecord]
    ) -> dict[str, str]:
        bindings = raw.get("agent_bindings")
        agent_bindings = (
            {
                str(agent_id): str(acct_id)
                for agent_id, acct_id in bindings.items()
                if isinstance(agent_id, str)
                and isinstance(acct_id, str)
                and agent_id.strip()
                and acct_id in accounts
            }
            if isinstance(bindings, dict)
            else {}
        )
        # Reconcile legacy/hand-edited character_id vs agent_bindings 1-to-1.
        for rec in accounts.values():
            if (
                rec.character_id
                and rec.character_id not in agent_bindings
                and rec.id not in agent_bindings.values()
            ):
                agent_bindings[rec.character_id] = rec.id
        for agent_id, acct_id in list(agent_bindings.items()):
            rec = accounts[acct_id]
            if rec.character_id is None:
                rec.character_id = agent_id
        return agent_bindings

    @staticmethod
    def _load_voice_account_id(
        raw: Mapping[str, Any], accounts: Mapping[str, ApprovedAccountRecord]
    ) -> str | None:
        raw_voice = raw.get("voice_account_id")
        voice_id = raw_voice if isinstance(raw_voice, str) and raw_voice in accounts else None
        if voice_id is None:
            voice_id = next((rec.id for rec in accounts.values() if rec.voice_bound), None)
        for rec in accounts.values():
            rec.voice_bound = rec.id == voice_id
        return voice_id

    @staticmethod
    def _load_chat_bindings(
        raw: Mapping[str, Any], accounts: Mapping[str, ApprovedAccountRecord]
    ) -> dict[str, str]:
        raw_chats = raw.get("chat_bindings")
        if not isinstance(raw_chats, dict):
            return {}
        return {
            str(sid).strip(): str(acct_id)
            for sid, acct_id in raw_chats.items()
            if isinstance(sid, str)
            and isinstance(acct_id, str)
            and sid.strip()
            and acct_id in accounts
        }

    def _ensure_loaded(self) -> dict[str, ApprovedAccountRecord]:
        if self._accounts is not None:
            return self._accounts
        raw = self._read_raw_registry()
        stored_accounts = raw.get("accounts")
        accounts_map = stored_accounts if isinstance(stored_accounts, dict) else {}
        accounts = {
            account_id_for_email(email): self._build_account_record(email, accounts_map)
            for email in APPROVED_ACCOUNT_EMAILS
        }
        self._agent_bindings = self._load_agent_bindings(raw, accounts)
        self._voice_account_id = self._load_voice_account_id(raw, accounts)
        self._chat_bindings = self._load_chat_bindings(raw, accounts)
        self._accounts = accounts
        return accounts

    def _save(self) -> None:
        assert self._accounts is not None
        payload = {
            "version": 1,
            "approved_emails": list(APPROVED_ACCOUNT_EMAILS),
            "voice_account_id": self._voice_account_id,
            "accounts": {acct_id: rec.to_dict() for acct_id, rec in self._accounts.items()},
            "agent_bindings": dict(self._agent_bindings),
            "chat_bindings": dict(self._chat_bindings),
        }
        tmp = self._path.with_name(
            f".{self._path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
        )
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp.unlink(missing_ok=True)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(payload, indent=2, ensure_ascii=False))
                fh.flush()
                os.fsync(fh.fileno())
            if os.name == "posix":
                os.chmod(tmp, 0o600)
            os.replace(tmp, self._path)
        except OSError:
            tmp.unlink(missing_ok=True)
            log.warning("accounts registry could not write %s", self._path, exc_info=True)

    def _resolve_account_locked(self, account_id_or_email: str) -> ApprovedAccountRecord:
        accounts = self._ensure_loaded()
        needle = str(account_id_or_email or "").strip()
        if needle in accounts:
            return accounts[needle]
        norm = normalize_email(needle)
        if norm in APPROVED_ACCOUNT_EMAILS:
            return accounts[account_id_for_email(norm)]
        raise ValueError(
            f"Account {account_id_or_email!r} is not in the 5 approved accounts."
        )

    def list_accounts(self) -> list[dict[str, Any]]:
        with self._lock:
            accounts = self._ensure_loaded()
            return [
                accounts[account_id_for_email(email)].to_dict()
                for email in APPROVED_ACCOUNT_EMAILS
            ]

    def get_account(self, account_id_or_email: str) -> dict[str, Any]:
        with self._lock:
            return self._resolve_account_locked(account_id_or_email).to_dict()

    def set_selected(
        self,
        account_id_or_email: str,
        *,
        selected: bool,
        services: list[str] | None = None,
        display_name: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            rec = self._resolve_account_locked(account_id_or_email)
            rec.selected = bool(selected)
            if display_name is not None and display_name.strip():
                rec.display_name = display_name.strip()[:80]
            if services is not None:
                valid = [
                    s for s in services if s in rec.services or s in SERVICE_SPEC_BY_ID
                ]
                rec.selected_services = valid
            self._save()
            return rec.to_dict()

    def bind_chrome_profile(
        self,
        account_id_or_email: str,
        *,
        profile_dir: str | None,
        profile_name: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            rec = self._resolve_account_locked(account_id_or_email)
            if profile_dir is None or not str(profile_dir).strip():
                rec.chrome_profile_dir = None
                rec.chrome_profile_name = None
            else:
                cleaned = str(profile_dir).strip()
                if not is_profile_dir(cleaned):
                    raise ValueError("Invalid Chrome profile directory name")
                rec.chrome_profile_dir = cleaned
                rec.chrome_profile_name = (profile_name or "").strip()[:80] or cleaned
            self._save()
            return rec.to_dict()

    def match_chrome_profiles(
        self,
        *,
        user_data: Path | None = None,
        auto_bind_exact_email: bool = False,
    ) -> dict[str, Any]:
        """Discover Chrome profile metadata and match against the 5 approved accounts."""
        discovery = discover_chrome_profiles(user_data=user_data)
        approved_by_email = {normalize_email(e): e for e in APPROVED_ACCOUNT_EMAILS}
        enriched: list[dict[str, Any]] = []
        changed = False
        with self._lock:
            accounts = self._ensure_loaded()
            for prof in discovery["profiles"]:
                prof_email = normalize_email(prof.get("email"))
                matched_email = approved_by_email.get(prof_email)
                matched_id = account_id_for_email(matched_email) if matched_email else None
                item = {
                    **prof,
                    "matched_account_id": matched_id,
                    "matched_account_email": matched_email,
                }
                enriched.append(item)
                if auto_bind_exact_email and matched_id and matched_id in accounts:
                    rec = accounts[matched_id]
                    if rec.chrome_profile_dir is None:
                        rec.chrome_profile_dir = prof["directory"]
                        rec.chrome_profile_name = prof.get("name") or prof["directory"]
                        changed = True
            if changed:
                self._save()
        return {
            **discovery,
            "profiles": enriched,
        }

    def update_service_status(
        self,
        account_id_or_email: str,
        service_id: str,
        *,
        status: ServiceStatus,
        verified_email: str | None = None,
        identity_mismatch: bool = False,
        mismatch_message: str | None = None,
        capability_state: str | None = None,
        capability_reason: str | None = None,
        last_error: str | None = None,
        flow_id: str | None = None,
    ) -> dict[str, Any]:
        if status not in SERVICE_STATUSES:
            raise ValueError(f"Unsupported status {status!r}")
        with self._lock:
            rec = self._resolve_account_locked(account_id_or_email)
            svc = rec.services.get(service_id)
            if svc is None:
                spec = SERVICE_SPEC_BY_ID.get(service_id)
                svc = AccountServiceState(
                    service_id=service_id,
                    label=spec.label if spec else service_id,
                    connection_method=spec.connection_method if spec else "custom_connector",
                    expected_email=rec.email,
                    supported=spec.supported if spec else True,
                    support_reason=spec.support_reason if spec else None,
                )
                rec.services[service_id] = svc
            svc.status = status
            svc.verified_email = verified_email
            svc.identity_mismatch = bool(identity_mismatch)
            svc.mismatch_message = mismatch_message
            svc.capability_state = capability_state
            svc.capability_reason = capability_reason
            svc.last_error = last_error
            svc.last_checked_at = _now_iso()
            svc.flow_id = flow_id
            self._save()
            return svc.to_dict()

    def register_custom_service(
        self,
        account_id_or_email: str,
        *,
        service_id: str,
        label: str,
        url: str = "",
        method: str = "custom_connector",
    ) -> dict[str, Any]:
        raw_id = str(service_id or "").strip().removeprefix("custom:")
        cleaned_id = account_id_for_email(raw_id)
        if not cleaned_id:
            raise ValueError("Custom service id is required")
        cleaned_url = url.strip()[:300]
        if cleaned_url:
            parsed = urlparse(cleaned_url)
            if parsed.username or parsed.password:
                raise ValueError("Custom service URL must not embed credentials")
        full_id = f"custom:{cleaned_id}"
        with self._lock:
            rec = self._resolve_account_locked(account_id_or_email)
            entry = {
                "id": full_id,
                "label": label.strip()[:80] or cleaned_id,
                "url": cleaned_url,
                "method": method,
            }
            rec.custom_services = [
                c for c in rec.custom_services if c.get("id") != full_id
            ] + [entry]
            rec.services[full_id] = AccountServiceState(
                service_id=full_id,
                label=entry["label"],
                connection_method=method,
                status="not_connected",
                expected_email=rec.email,
                custom_connector_id=cleaned_id,
                custom_url=entry["url"] or None,
                supported=True,
            )
            if full_id not in rec.selected_services:
                rec.selected_services.append(full_id)
            self._save()
            return rec.to_dict()

    def _clear_account_binding_locked(self, rec: ApprovedAccountRecord) -> None:
        """Remove every agent/character link pointing to *rec*."""
        for aid in [k for k, acct_id in self._agent_bindings.items() if acct_id == rec.id]:
            self._agent_bindings.pop(aid, None)
        if rec.character_id:
            self._agent_bindings.pop(rec.character_id, None)
        rec.character_id = None

    def _bind_agent_locked(
        self,
        accounts: Mapping[str, ApprovedAccountRecord],
        agent_key: str,
        rec: ApprovedAccountRecord,
    ) -> None:
        """Enforce strict 1-agent-to-1-account isolation for *agent_key* <-> *rec*."""
        self._agent_bindings.pop(agent_key, None)
        for other in accounts.values():
            if other.id != rec.id and other.character_id == agent_key:
                other.character_id = None
        self._clear_account_binding_locked(rec)
        self._agent_bindings[agent_key] = rec.id
        rec.character_id = agent_key

    def bind_character(
        self,
        account_id_or_email: str,
        *,
        character_id: str | None,
    ) -> dict[str, Any]:
        with self._lock:
            accounts = self._ensure_loaded()
            rec = self._resolve_account_locked(account_id_or_email)
            cleaned = (character_id or "").strip() or None
            if cleaned is None:
                self._clear_account_binding_locked(rec)
            else:
                self._bind_agent_locked(accounts, cleaned, rec)
            self._save()
            return rec.to_dict()

    def bind_agent_account(self, agent_id: str, account_id_or_email: str | None) -> dict[str, Any]:
        agent_key = str(agent_id or "").strip()
        if not agent_key:
            raise ValueError("agent_id is required")
        with self._lock:
            accounts = self._ensure_loaded()
            if account_id_or_email is None or not str(account_id_or_email).strip():
                self._agent_bindings.pop(agent_key, None)
                for rec in accounts.values():
                    if rec.character_id == agent_key:
                        rec.character_id = None
                self._save()
                return {"agent_id": agent_key, "account_id": None, "account_email": None}
            rec = self._resolve_account_locked(account_id_or_email)
            self._bind_agent_locked(accounts, agent_key, rec)
            self._save()
            return {
                "agent_id": agent_key,
                "account_id": rec.id,
                "account_email": rec.email,
                "chrome_profile_dir": rec.chrome_profile_dir,
            }

    def set_agent_cli_account(
        self,
        account_id_or_email: str,
        *,
        platform: str,
        cli_account_id: str,
    ) -> dict[str, Any]:
        with self._lock:
            rec = self._resolve_account_locked(account_id_or_email)
            rec.agent_account_ids[str(platform)] = str(cli_account_id)
            self._save()
            return rec.to_dict()

    def resolve_agent_account_context(self, agent_id: str) -> AgentAccountContext:
        """Return the isolated account context for *agent_id*, never leaking siblings."""
        agent_key = str(agent_id or "").strip()
        if not agent_key:
            return AgentAccountContext(
                agent_id="",
                account_id=None,
                account_email=None,
                chrome_profile_dir=None,
                agent_account_ids={},
            )
        with self._lock:
            accounts = self._ensure_loaded()
            acct_id = self._agent_bindings.get(agent_key)
            rec = accounts.get(acct_id) if acct_id else None
            if rec is None:
                for candidate in accounts.values():
                    if candidate.character_id == agent_key:
                        rec = candidate
                        break
            if rec is None:
                return AgentAccountContext(
                    agent_id=agent_key,
                    account_id=None,
                    account_email=None,
                    chrome_profile_dir=None,
                    agent_account_ids={},
                )
            return AgentAccountContext(
                agent_id=agent_key,
                account_id=rec.id,
                account_email=rec.email,
                chrome_profile_dir=rec.chrome_profile_dir,
                agent_account_ids=dict(rec.agent_account_ids),
            )

    @staticmethod
    def _voice_context_for_record(rec: ApprovedAccountRecord | None) -> VoiceAccountContext:
        if rec is None:
            return VoiceAccountContext(
                account_id=None,
                account_email=None,
                chrome_profile_dir=None,
                chrome_profile_name=None,
                agent_account_ids={},
            )
        google_svc = None
        for sid in ("gemini", "antigravity"):
            candidate = rec.services.get(sid)
            if candidate is not None and (
                candidate.identity_mismatch
                or candidate.status != "not_connected"
                or candidate.verified_email
            ):
                google_svc = candidate
                break
        if google_svc is None:
            google_svc = rec.services.get("gemini") or rec.services.get("antigravity")
        return VoiceAccountContext(
            account_id=rec.id,
            account_email=rec.email,
            chrome_profile_dir=rec.chrome_profile_dir,
            chrome_profile_name=rec.chrome_profile_name,
            agent_account_ids=dict(rec.agent_account_ids),
            google_service_id=google_svc.service_id if google_svc else None,
            google_service_status=google_svc.status if google_svc else None,
            verified_email=google_svc.verified_email if google_svc else None,
            identity_mismatch=bool(google_svc.identity_mismatch) if google_svc else False,
            mismatch_message=google_svc.mismatch_message if google_svc else None,
        )

    def bind_voice_account(self, account_id_or_email: str | None) -> dict[str, Any]:
        """Bind exactly one approved account (or clear with ``None``) for voice calls."""
        with self._lock:
            accounts = self._ensure_loaded()
            if account_id_or_email is None or not str(account_id_or_email).strip():
                self._voice_account_id = None
                for rec in accounts.values():
                    rec.voice_bound = False
                self._save()
                return {
                    "account_id": None,
                    "account_email": None,
                    "chrome_profile_dir": None,
                    "chrome_profile_name": None,
                    "voice_bound": False,
                }
            rec = self._resolve_account_locked(account_id_or_email)
            for other in accounts.values():
                other.voice_bound = other.id == rec.id
            self._voice_account_id = rec.id
            self._save()
            return {
                "account_id": rec.id,
                "account_email": rec.email,
                "chrome_profile_dir": rec.chrome_profile_dir,
                "chrome_profile_name": rec.chrome_profile_name,
                "voice_bound": True,
            }

    def resolve_voice_account_context(self) -> VoiceAccountContext:
        """Return the isolated non-secret voice account context, never leaking siblings."""
        with self._lock:
            accounts = self._ensure_loaded()
            rec = accounts.get(self._voice_account_id) if self._voice_account_id else None
            return self._voice_context_for_record(rec)

    def bind_chat_account(
        self, session_id: str, account_id_or_email: str | None
    ) -> dict[str, Any]:
        """Bind a chat or voice ``session_id`` to one approved account (or unbind)."""
        sid = str(session_id or "").strip()
        if not sid:
            raise ValueError("session_id is required")
        with self._lock:
            self._ensure_loaded()
            if account_id_or_email is None or not str(account_id_or_email).strip():
                self._chat_bindings.pop(sid, None)
                remember_session_account(sid, None)
                self._save()
                return {
                    "session_id": sid,
                    "account_id": None,
                    "account_email": None,
                    "chrome_profile_dir": None,
                    "chrome_profile_name": None,
                }
            rec = self._resolve_account_locked(account_id_or_email)
            self._chat_bindings[sid] = rec.id
            remember_session_account(sid, rec.email)
            self._save()
            return {
                "session_id": sid,
                "account_id": rec.id,
                "account_email": rec.email,
                "chrome_profile_dir": rec.chrome_profile_dir,
                "chrome_profile_name": rec.chrome_profile_name,
            }

    def resolve_chat_account_context(self, session_id: str) -> ChatAccountContext:
        """Return the isolated non-secret account context bound to *session_id*."""
        sid = str(session_id or "").strip()
        if not sid:
            return ChatAccountContext(
                session_id="",
                account_id=None,
                account_email=None,
                chrome_profile_dir=None,
                chrome_profile_name=None,
                agent_account_ids={},
            )
        with self._lock:
            accounts = self._ensure_loaded()
            acct_id = self._chat_bindings.get(sid)
            rec = accounts.get(acct_id) if acct_id else None
            if rec is None:
                remembered = session_account_for(sid)
                if remembered:
                    rec = accounts.get(account_id_for_email(remembered))
            if rec is None:
                return ChatAccountContext(
                    session_id=sid,
                    account_id=None,
                    account_email=None,
                    chrome_profile_dir=None,
                    chrome_profile_name=None,
                    agent_account_ids={},
                )
            return ChatAccountContext(
                session_id=sid,
                account_id=rec.id,
                account_email=rec.email,
                chrome_profile_dir=rec.chrome_profile_dir,
                chrome_profile_name=rec.chrome_profile_name,
                agent_account_ids=dict(rec.agent_account_ids),
            )

    def wizard_summary(self) -> dict[str, Any]:
        """Aggregate setup readiness and counts across the 5 approved accounts."""
        accounts = self.list_accounts()
        voice_ctx = self.resolve_voice_account_context()
        selected = [a for a in accounts if a["selected"]]
        counts = {s: 0 for s in SERVICE_STATUSES}
        mismatches: list[dict[str, Any]] = []
        for acct in accounts:
            for sid in acct["selected_services"]:
                svc = acct["services"].get(sid)
                if not svc:
                    continue
                status = svc.get("status", "not_connected")
                counts[status] = counts.get(status, 0) + 1
                if svc.get("identity_mismatch"):
                    mismatches.append(
                        {
                            "account_id": acct["id"],
                            "expected_email": acct["email"],
                            "verified_email": svc.get("verified_email"),
                            "service_id": sid,
                            "label": svc.get("label"),
                            "message": svc.get("mismatch_message"),
                        }
                    )
        with self._lock:
            self._ensure_loaded()
            chat_bindings_count = len(self._chat_bindings)
        return {
            "total_approved": len(accounts),
            "selected_count": len(selected),
            "status_counts": counts,
            "mismatches": mismatches,
            "voice_account_id": voice_ctx.account_id,
            "voice_account_email": voice_ctx.account_email,
            "chat_bindings_count": chat_bindings_count,
            "service_catalog": [s.to_dict() for s in ACCOUNT_SERVICES],
        }


_SESSION_ACCOUNTS_LOCK = threading.Lock()
_SESSION_ACCOUNTS: dict[str, str] = {}


def remember_session_account(session_id: str, account_email: str | None) -> None:
    """Bind an active approved account email to *session_id* in memory."""
    sid = str(session_id or "").strip()
    if not sid:
        return
    raw = str(account_email or "").strip()
    if not raw:
        with _SESSION_ACCOUNTS_LOCK:
            _SESSION_ACCOUNTS.pop(sid, None)
        return
    resolved = resolve_approved_email(raw)
    if resolved is None:
        return
    with _SESSION_ACCOUNTS_LOCK:
        _SESSION_ACCOUNTS[sid] = resolved


def session_account_for(session_id: str) -> str | None:
    """Return the active approved account email remembered for *session_id*, if any."""
    sid = str(session_id or "").strip()
    if not sid:
        return None
    with _SESSION_ACCOUNTS_LOCK:
        return _SESSION_ACCOUNTS.get(sid)


def voice_account_snapshot(
    session_id: str | None = None,
    *,
    registry: AccountRegistry | None = None,
) -> dict[str, str]:
    """Return non-secret ``account_email`` and ``chrome_profile_dir`` for voice calls."""
    try:
        reg = registry or AccountRegistry()
        email: str | None = None
        chrome_dir: str | None = None
        sid = str(session_id or "").strip()
        if sid:
            candidates = (sid, sid.removeprefix("voice:")) if sid.startswith("voice:") else (sid,)
            for cand in candidates:
                if not cand:
                    continue
                chat_ctx = reg.resolve_chat_account_context(cand)
                if chat_ctx.account_email:
                    email = chat_ctx.account_email
                    chrome_dir = chat_ctx.chrome_profile_dir
                    break
        if not email:
            voice_ctx = reg.resolve_voice_account_context()
            email = voice_ctx.account_email
            chrome_dir = voice_ctx.chrome_profile_dir
        if email and not chrome_dir:
            chrome_dir = resolve_chrome_profile_directory(email)
    except (OSError, ValueError, RuntimeError) as exc:
        log.debug("voice account snapshot skipped: %s", exc)
        return {}
    snap: dict[str, str] = {}
    if email:
        snap["account_email"] = email
    if chrome_dir:
        snap["chrome_profile_dir"] = chrome_dir
    return snap


__all__ = [
    "AccountRegistry",
    "AgentAccountContext",
    "ChatAccountContext",
    "VoiceAccountContext",
    "remember_session_account",
    "session_account_for",
    "voice_account_snapshot",
]
