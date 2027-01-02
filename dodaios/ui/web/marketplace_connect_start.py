"""Turn an auth handler's ``start()`` failure into the connect dialog's answer.

Kept apart from ``marketplace_routes`` so the route stays one call. Provider
text never crosses this boundary: a rejected OAuth client becomes the fixed
``client_rejected`` code, anything else the sanitized fixed message.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException

from dodaios.marketplace.auth import (
    ERROR_CLIENT_REJECTED,
    AuthHandler,
    AuthSession,
    ClientRegistrationRejected,
    sanitize_provider_error,
)

log = logging.getLogger(__name__)


async def start_connect_flow(handler: AuthHandler, spec: Any, plugin_id: str) -> AuthSession:
    """Start the provider flow or raise the HTTP error the dialog maps."""
    try:
        return await handler.start(spec)
    except ClientRegistrationRejected as exc:
        # The built-in (or own) OAuth client is gone at the provider. Retrying
        # the browser sign-in cannot help, so the dialog offers the person's
        # own client and the token fallback instead of "try again".
        log.warning("plugin %s connect/start: provider rejected the OAuth client", plugin_id)
        raise HTTPException(status_code=409, detail=ERROR_CLIENT_REJECTED) from exc
    except Exception as exc:  # noqa: BLE001  # broad-except: plugin auth boundary, one sanitized 502
        log.warning("plugin %s connect/start failed (%s)", plugin_id, type(exc).__name__)
        raise HTTPException(
            status_code=502,
            detail=sanitize_provider_error(str(exc)),
        ) from exc
