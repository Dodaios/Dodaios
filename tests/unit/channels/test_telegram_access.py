"""The Telegram owner gate on its own: pure in-memory identities, no bot, no network."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.channels.telegram_access import (
    OWNER_ID_ENV,
    is_owner_private,
    owner_user_id,
    valid_owner_id,
)

OWNER = 4242


def _user(user_id: Any = OWNER) -> SimpleNamespace:
    return SimpleNamespace(id=user_id)


def _chat(chat_id: Any = OWNER, chat_type: str = "private") -> SimpleNamespace:
    return SimpleNamespace(id=chat_id, type=chat_type)


@pytest.fixture(autouse=True)
def _no_env_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(OWNER_ID_ENV, raising=False)


def _cfg(owner: Any = str(OWNER)) -> SimpleNamespace:
    return SimpleNamespace(owner_user_id=owner)


def test_owner_in_private_chat_is_accepted() -> None:
    assert is_owner_private(_user(), _chat(), _cfg()) is True


@pytest.mark.parametrize(
    ("user", "chat"),
    [
        (_user(OWNER + 1), _chat(OWNER + 1)),  # a stranger in their own private chat
        (_user(OWNER + 1), _chat()),  # a stranger claiming the owner's chat
        (_user(), _chat(OWNER + 1)),  # the owner's ID inside another chat
        (_user(), _chat(chat_type="group")),
        (_user(), _chat(chat_type="supergroup")),
        (_user(str(OWNER)), _chat()),  # a string ID is not a verified user ID
        (_user(), _chat(str(OWNER))),
        (_user(True), _chat()),  # bool is never an ID
        (None, _chat()),
        (_user(), None),
    ],
)
def test_anyone_but_the_owner_in_private_is_rejected(user: Any, chat: Any) -> None:
    assert is_owner_private(user, chat, _cfg()) is False


@pytest.mark.parametrize("owner", ["", "0", "-1", "abc", "1" * 17, OWNER, None])
def test_unset_or_invalid_owner_rejects_everyone(owner: Any) -> None:
    assert owner_user_id(_cfg(owner)) is None
    assert is_owner_private(_user(), _chat(), _cfg(owner)) is False


def test_environment_owner_overrides_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(OWNER_ID_ENV, "777")
    assert owner_user_id(_cfg()) == 777
    assert is_owner_private(_user(), _chat(), _cfg()) is False
    assert is_owner_private(_user(777), _chat(777), _cfg()) is True
    monkeypatch.setenv(OWNER_ID_ENV, "")
    assert is_owner_private(_user(), _chat(), _cfg()) is False


@pytest.mark.parametrize(
    ("value", "valid"),
    [(1, True), (10**15, True), (10**16, False), (0, False), (-5, False),
     (True, False), ("42", False), (4.0, False), (None, False)],
)
def test_valid_owner_id_accepts_only_positive_ints_up_to_16_digits(
    value: object, valid: bool
) -> None:
    assert valid_owner_id(value) is valid
