"""The interactive coding CLI uses the user's macOS login Keychain."""
from types import SimpleNamespace

import pytest

from dodaios.google_cli import auth_service


@pytest.mark.parametrize("code", [0, 44])
def test_keychain_status_requests_metadata_only(monkeypatch, code):
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return SimpleNamespace(returncode=code)

    monkeypatch.setattr(auth_service, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(auth_service.subprocess, "run", run)
    assert auth_service._agy_keyring_login_present() is (code == 0)
    assert calls == [[
        "/usr/bin/security", "find-generic-password", "-s", "gemini", "-a", "antigravity"
    ]]


@pytest.mark.parametrize("code", [0, 44, 1])
def test_disconnect_reports_keychain_failure(monkeypatch, code):
    monkeypatch.setattr(auth_service, "sys", SimpleNamespace(platform="darwin"))

    def command(action):
        assert action == "delete-generic-password"
        return code

    monkeypatch.setattr(auth_service, "_mac_keychain", command)
    if code == 1:
        with pytest.raises(OSError):
            auth_service._delete_agy_keyring_login()
    else:
        auth_service._delete_agy_keyring_login()
