"""A dict-backed credential store, so tests never touch the real OS keyring."""

from __future__ import annotations

from collections.abc import Sequence


class FakeSecretStore:
    """The ``SecretStore`` shape of ``dodaios.society.credentials``."""

    def __init__(self, *, refuse: bool = False) -> None:
        self.values: dict[str, str] = {}
        self.refuse = refuse
        #: The system's password store waits for its unlock: nothing can be read.
        self.locked = False
        self.reads = 0

    def get(self, slot: str) -> str | None:
        self.reads += 1
        return None if self.locked else self.values.get(slot)

    def refuses(self, slots: Sequence[str]) -> bool:
        return self.locked

    def set(self, slot: str, value: str) -> bool:
        if self.refuse:
            return False
        self.values[slot] = value
        return True

    def delete(self, slot: str) -> bool:
        self.values.pop(slot, None)
        return True
