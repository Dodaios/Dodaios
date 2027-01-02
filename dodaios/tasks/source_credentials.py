"""Write-only source credentials on the existing portable secret backend."""

import logging
from typing import Any

from dodaios.core.config import delete_secret, get_secret, set_secret
from dodaios.core.credential_file import unreadable_copy
from dodaios.core.redact import public_slot

from .webhook_auth import _slot as _webhook_slot

log = logging.getLogger(__name__)

FIELDS = ("username", "password", "token")


def slot(row: dict[str, Any], field: str) -> str:
    if field not in FIELDS:
        raise ValueError("Unknown credential field")
    name = f"routine_source_{row['id']}_{row['created_at_ns']}_{field}"
    return public_slot(name) if field == "username" else name


def read(row: dict[str, Any]) -> dict[str, str]:
    return {field: get_secret(slot(row, field)) or "" for field in FIELDS}


def save(row: dict[str, Any], values: dict[str, str]) -> None:
    for field, value in values.items():
        if not value:
            delete_secret(slot(row, field))
            if get_secret(slot(row, field)):
                raise RuntimeError("Credential could not be cleared")
            continue
        if not set_secret(slot(row, field), value):
            raise RuntimeError("Credential storage failed; retry in the connection panel")


def forget(row: dict[str, Any]) -> None:
    """Delete what a routine that is gone kept in the store: its webhook token, its logins."""
    for name in (_webhook_slot(row), *(slot(row, field) for field in FIELDS)):
        if not delete_secret(name) and unreadable_copy(name) is None:
            log.warning("routine %s: a stored credential could not be deleted", row["id"])


def presence(row: dict[str, Any]) -> dict[str, bool]:
    return {field: bool(value) for field, value in read(row).items()}
