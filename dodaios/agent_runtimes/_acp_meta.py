"""Serialization helpers for rebuilding ``AcpTurn`` state from hosted metadata."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def _mcp_servers_from_meta(mcp_cls: type[Any], raw_servers: Any) -> list[Any]:
    servers: list[Any] = []
    for raw in raw_servers or ():
        if not isinstance(raw, Mapping):
            continue
        servers.append(
            mcp_cls(
                name=str(raw.get("name") or ""),
                url=str(raw.get("url") or ""),
                headers={str(k): str(v) for k, v in (raw.get("headers") or {}).items()},
                command=str(raw.get("command") or ""),
                args=[str(a) for a in (raw.get("args") or ())],
                env={str(k): str(v) for k, v in (raw.get("env") or {}).items()},
            )
        )
    return servers


def _opt_str(data: Mapping[str, Any], key: str) -> str | None:
    value = data.get(key)
    return str(value) if value else None


def _opt_dict(data: Mapping[str, Any], key: str) -> dict[str, Any] | None:
    value = data.get(key)
    return dict(value) if isinstance(value, Mapping) else None


def acp_turn_from_hosted_meta(
    cls: type[Any], mcp_cls: type[Any], turn_id: str, data: Mapping[str, Any]
) -> Any:
    raw_window = data.get("context_window")
    return cls(
        turn_id=turn_id,
        cwd=str(data.get("cwd") or ""),
        prompt_text=str(data.get("prompt_text") or ""),
        resume=_opt_str(data, "resume"),
        mcp_servers=_mcp_servers_from_meta(mcp_cls, data.get("mcp_servers")),
        auto_allow=bool(data.get("auto_allow")),
        auto_deny=bool(data.get("auto_deny")),
        always_ask=bool(data.get("always_ask")),
        client_name=str(data.get("client_name") or "dodaios"),
        client_version=str(data.get("client_version") or ""),
        report_session=_opt_str(data, "report_session"),
        session_meta=_opt_dict(data, "session_meta"),
        prompt_meta=_opt_dict(data, "prompt_meta"),
        mode=str(data.get("mode") or ""),
        model=str(data.get("model") or ""),
        effort=str(data.get("effort") or ""),
        supported_mcp_only=bool(data.get("supported_mcp_only")),
        idle_limit=bool(data.get("idle_limit", True)),
        sign_in_hint=str(data.get("sign_in_hint") or ""),
        runner=str(data.get("runner") or ""),
        context_window=int(raw_window) if isinstance(raw_window, int) else None,
        context_model=str(data.get("context_model") or ""),
    )
