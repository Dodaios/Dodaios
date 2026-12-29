# dodaios/cli_ctl/client.py
"""Thin httpx wrapper that speaks to a Jarvis server with the control key.

The same program serves the person in their terminal and the assistant
through its CLI tool (``dodaios.clis.tool``). The tool marks every program it
starts with :data:`ASSISTANT_CALLER_ENV`. Under that mark the client refuses
every route the app keeps from the assistant (``app_actions.catalog``):
credentials, the control plane, the kill switches, the brain switch and the
person's locks stay the person's. Without the mark nothing changes.
"""
from __future__ import annotations

import os
import posixpath
import re
from typing import Any, Final
from urllib.parse import unquote, urlsplit

import httpx

#: Set by the assistant's CLI tool in the environment of every program it starts.
ASSISTANT_CALLER_ENV: Final = "DODAIOS_CLI_CALLER"
#: The value that names the assistant as the caller.
ASSISTANT: Final = "assistant"
#: What the assistant is told when it reaches for such a route.
KEPT_FROM_ASSISTANT: Final = (
    "Only the person can do this, in the app or in their own terminal. "
    "The assistant cannot reach this route."
)
_SLASHES: Final = re.compile(r"/{2,}")


def for_assistant() -> bool:
    """Whether this program was started by the assistant's CLI tool."""
    return os.environ.get(ASSISTANT_CALLER_ENV, "").strip().lower() == ASSISTANT


def route_path(path: str) -> str:
    """The normalized path the server routes ``path`` to."""
    found = urlsplit(path).path if "://" in path else path.split("?", 1)[0].split("#", 1)[0]
    decoded = found
    for _ in range(3):
        next_decoded = unquote(decoded)
        if next_decoded == decoded:
            break
        decoded = next_decoded
    decoded = decoded.replace("\\", "/")
    normalized = posixpath.normpath("/" + decoded.lstrip("/"))
    plain = _SLASHES.sub("/", normalized)
    return plain.rstrip("/") or "/"


def kept_from_assistant(path: str) -> bool:
    """Whether the assistant is the caller and the app keeps ``path`` from it."""
    if not for_assistant():
        return False
    if "://" in path or "\\" in path or "\r" in path or "\n" in path:
        return True
    from dodaios.app_actions.catalog import is_excluded

    return is_excluded(route_path(path))


class ApiError(Exception):
    """A request failed. `status_code` is None for transport-level failures.

    ``base_url`` is set on transport failures so callers can run the
    cause-specific unreachable diagnosis (`dodaios.cli_ctl.doctor`).
    """

    def __init__(self, message: str, status_code: int | None = None,
                 payload: Any = None, base_url: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.payload = payload
        self.base_url = base_url


class JarvisClient:
    def __init__(
        self,
        base_url: str,
        control_key: str | None,
        *,
        timeout: float = 30.0,
        connect_timeout: float = 2.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        headers = {}
        if control_key:
            headers["Authorization"] = f"Bearer {control_key}"
        # Split timeouts: a down/absent server must fail in ~2 s (connect),
        # while a legitimately slow endpoint may still stream for `timeout`.
        self._client = httpx.Client(
            base_url=base_url, headers=headers,
            timeout=httpx.Timeout(timeout, connect=min(connect_timeout, timeout)),
            transport=transport,
        )
        self.base_url = base_url
        self.has_auth = bool(control_key)
        self._connect_timeout = min(connect_timeout, timeout)

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any | None = None,
        headers: dict[str, str] | None = None,
        timeout_s: float | None = None,
    ) -> Any:
        if kept_from_assistant(path):
            # Refused before anything is sent: the control key would let it through.
            raise ApiError(KEPT_FROM_ASSISTANT, 403, payload=KEPT_FROM_ASSISTANT)
        try:
            request_kwargs: dict[str, Any] = {"params": params, "json": json}
            if headers:
                request_kwargs["headers"] = headers
            if timeout_s is not None:
                bounded_timeout = max(0.1, float(timeout_s))
                request_kwargs["timeout"] = httpx.Timeout(
                    bounded_timeout,
                    connect=min(self._connect_timeout, bounded_timeout),
                )
            resp = self._client.request(method.upper(), path, **request_kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            # Deliberately terse: the CLI layers replace this with the
            # cause-specific doctor.unreachable_message (running-but-booting /
            # crashed-stale-session / not-started / remote-target all get
            # DIFFERENT advice — one canned "start the app" is often wrong).
            raise ApiError(
                f"Dodaios at {self.base_url} is unreachable.",
                None, base_url=self.base_url,
            ) from exc
        except httpx.TransportError as exc:
            raise ApiError(
                f"Dodaios at {self.base_url} is unreachable: {exc}",
                None, base_url=self.base_url,
            ) from exc

        if resp.status_code >= 400:
            detail: Any
            try:
                body = resp.json()
                detail = body.get("detail", body) if isinstance(body, dict) else body
            except ValueError:
                detail = resp.text
            raise ApiError(
                f"HTTP {resp.status_code}: {detail}",
                resp.status_code,
                payload=detail,
            )

        if not resp.content:
            return None
        try:
            return resp.json()
        except ValueError:
            return resp.text

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> JarvisClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
