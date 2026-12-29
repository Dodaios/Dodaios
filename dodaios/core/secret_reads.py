"""Tell a locked credential store from an entry that is gone.

``dodaios.core.config.get_secret`` answers ``None`` for both.
"""

from __future__ import annotations

import logging
from collections.abc import Collection

from . import config as cfg
from .credential_file import refused_file

__all__ = ["secret_reads_refused"]

log = logging.getLogger(__name__)


def secret_reads_refused(keys: Collection[str]) -> bool:
    """Whether a credential store refuses to say if it holds ``keys``: the OS one is locked or
    declined, the file is held by another program or belongs to another account.

    ``get_secret`` remembers its ``None``: that answer is dropped here, so the next read finds
    a value once the store is unlocked.
    """
    cfg._ensure_keyring_backend()
    with cfg._SECRET_REVISION_LOCK:
        for cached in [cached for cached in cfg._SECRET_CACHE if cached[0] in keys]:
            del cfg._SECRET_CACHE[cached]
    if refused_file():
        return True
    try:
        import keyring

        fallback = cfg._FILE_BACKEND_ACTIVE
        backend = cfg._PLATFORM_KEYRING_BACKEND if fallback else keyring.get_keyring()
        if backend is not None:
            for key in keys:
                backend.get_password(cfg.KEYRING_SERVICE, key)
    except Exception as exc:  # broad-except: a backend raises its own types; none is an answer
        log.debug("credential store refused a read (%s)", type(exc).__name__)
        return True
    return False
