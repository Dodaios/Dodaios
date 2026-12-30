"""Unit tests for IDE browser profile discovery, import, and routes."""

from __future__ import annotations

import contextlib
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dodaios.agentic_ide import browser_profile_import as bpi
from dodaios.core import control_key
from dodaios.ui.web import browser_import_routes
from dodaios.ui.web.browser_import_routes import router as browser_import_router
from dodaios.ui.web.surface_security import caller_gate


def _make_chrome_tree(base: Path) -> Path:
    """Create a realistic temporary Chromium User Data directory tree."""
    user_data = base / "Google" / "Chrome" / "User Data"
    default_dir = user_data / "Default"
    work_dir = user_data / "Profile 1"
    omitted_dir = user_data / "System Profile"
    default_dir.mkdir(parents=True)
    work_dir.mkdir(parents=True)
    omitted_dir.mkdir(parents=True)

    local_state = {
        "profile": {
            "profiles_order": ["Profile 1", "Default"],
            "info_cache": {
                "Default": {"name": "Personal", "user_name": "me@example.com"},
                "Profile 1": {"name": "Work", "user_name": "work@example.com"},
                "System Profile": {
                    "name": "System",
                    "is_omitted_from_profile_list": True,
                },
            },
        }
    }
    (user_data / "Local State").write_text(json.dumps(local_state), encoding="utf-8")

    bookmarks = {
        "roots": {
            "bookmark_bar": {
                "type": "folder",
                "children": [
                    {"type": "url", "name": "Docs", "url": "https://docs.example.com"},
                    {"type": "url", "name": "Repo", "url": "https://github.com/example/repo"},
                ],
            }
        }
    }
    (work_dir / "Bookmarks").write_text(json.dumps(bookmarks), encoding="utf-8")
    (work_dir / "Preferences").write_text(
        json.dumps(
            {
                "profile": {"name": "Work"},
                "intl": {"accept_languages": "en-US,en"},
                "homepage": "https://work.example.com",
            }
        ),
        encoding="utf-8",
    )

    cookie_dir = work_dir / "Network"
    cookie_dir.mkdir(parents=True)
    with contextlib.closing(sqlite3.connect(cookie_dir / "Cookies")) as conn:
        conn.execute(
            "CREATE TABLE cookies ("
            "host_key TEXT, name TEXT, value TEXT, path TEXT, "
            "expires_utc INTEGER, is_secure INTEGER, is_httponly INTEGER)"
        )
        conn.execute(
            "INSERT INTO cookies VALUES (?, ?, ?, ?, ?, ?, ?)",
            (".example.com", "theme", "dark", "/", 0, 1, 0),
        )
        # Encrypted row has empty plaintext value and should be skipped honestly.
        conn.execute(
            "INSERT INTO cookies VALUES (?, ?, ?, ?, ?, ?, ?)",
            (".example.com", "session_enc", "", "/", 0, 1, 1),
        )
        conn.commit()

    return user_data


def _make_firefox_tree(base: Path) -> tuple[Path, Path]:
    """Create a realistic temporary Firefox profile root with profiles.ini and SQLite DBs."""
    ff_root = base / "Mozilla" / "Firefox"
    prof_dir = ff_root / "Profiles" / "abcd1234.default-release"
    prof_dir.mkdir(parents=True)

    (ff_root / "profiles.ini").write_text(
        "[General]\nStartWithLastProfile=1\n\n"
        "[Profile0]\nName=default-release\nIsRelative=1\nPath=Profiles/abcd1234.default-release\n",
        encoding="utf-8",
    )
    (prof_dir / "prefs.js").write_text(
        'user_pref("browser.startup.homepage", "about:home");\n',
        encoding="utf-8",
    )

    with contextlib.closing(sqlite3.connect(prof_dir / "cookies.sqlite")) as conn:
        conn.execute(
            "CREATE TABLE moz_cookies ("
            "host TEXT, name TEXT, value TEXT, path TEXT, "
            "expiry INTEGER, isSecure INTEGER, isHttpOnly INTEGER)"
        )
        conn.execute(
            "INSERT INTO moz_cookies VALUES (?, ?, ?, ?, ?, ?, ?)",
            (".mozilla.org", "sid", "abc123", "/", 1893456000, 1, 1),
        )
        conn.commit()

    with contextlib.closing(sqlite3.connect(prof_dir / "places.sqlite")) as conn:
        conn.execute("CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url TEXT)")
        conn.execute("CREATE TABLE moz_bookmarks (id INTEGER PRIMARY KEY, fk INTEGER, title TEXT)")
        conn.execute("INSERT INTO moz_places VALUES (1, 'https://developer.mozilla.org')")
        conn.execute("INSERT INTO moz_bookmarks VALUES (1, 1, 'MDN')")
        conn.commit()

    return ff_root, prof_dir


def test_discover_windows_chrome_and_firefox_profiles(tmp_path: Path) -> None:
    local_app = tmp_path / "Local"
    roaming_app = tmp_path / "Roaming"
    _make_chrome_tree(local_app)
    _make_firefox_tree(roaming_app)

    env = {"LOCALAPPDATA": str(local_app), "APPDATA": str(roaming_app)}
    profiles = bpi.discover_external_profiles(platform="win32", env=env, home=tmp_path)

    chrome_profiles = [p for p in profiles if p.browser == "chrome"]
    assert [p.display_name for p in chrome_profiles] == ["Work", "Personal"]
    assert chrome_profiles[0].email == "work@example.com"
    assert "App-Bound Encryption" in chrome_profiles[0].platform_note

    firefox_profiles = [p for p in profiles if p.browser == "firefox"]
    assert len(firefox_profiles) == 1
    assert firefox_profiles[0].display_name == "default-release"
    assert "SQLite" in firefox_profiles[0].platform_note


def test_discover_macos_includes_safari_and_keychain_note(tmp_path: Path) -> None:
    chrome_default = tmp_path / "Library" / "Application Support" / "Google" / "Chrome" / "Default"
    chrome_default.mkdir(parents=True)
    safari_dir = tmp_path / "Library" / "Safari"
    safari_dir.mkdir(parents=True)

    profiles = bpi.discover_external_profiles(platform="darwin", env={}, home=tmp_path)
    by_browser = {p.browser: p for p in profiles}
    assert "chrome" in by_browser
    assert "Keychain" in by_browser["chrome"].platform_note
    assert "safari" in by_browser
    assert "Full Disk Access" in by_browser["safari"].platform_note


def test_discover_headless_missing_paths_returns_empty(tmp_path: Path) -> None:
    missing_home = tmp_path / "nonexistent_home"
    profiles = bpi.discover_external_profiles(
        platform="linux",
        env={"XDG_CONFIG_HOME": str(tmp_path / "missing_xdg")},
        home=missing_home,
    )
    assert profiles == []


def test_import_list_and_delete_chrome_and_firefox_profiles(tmp_path: Path) -> None:
    local_app = tmp_path / "Local"
    roaming_app = tmp_path / "Roaming"
    data_dir = tmp_path / "data"
    user_data = _make_chrome_tree(local_app)
    _, ff_prof = _make_firefox_tree(roaming_app)

    chrome_work = user_data / "Profile 1"
    imported_chrome = bpi.import_browser_profile(
        browser="chrome",
        source_path=chrome_work,
        name="My Work Chrome",
        data_dir=data_dir,
        platform="win32",
    )
    assert imported_chrome.name == "My Work Chrome"
    assert imported_chrome.bookmark_count == 2
    assert imported_chrome.cookie_count == 1
    assert "bookmarks" in imported_chrome.imported_items
    assert "preferences" in imported_chrome.imported_items
    assert "cookies" in imported_chrome.imported_items
    assert Path(imported_chrome.profile_dir).parent == (data_dir / bpi.PROFILES_DIR_NAME).resolve()
    assert (Path(imported_chrome.profile_dir) / "manifest.json").is_file()
    # Original source directory remains intact.
    assert (chrome_work / "Bookmarks").is_file()

    imported_ff = bpi.import_browser_profile(
        browser="firefox",
        source_path=ff_prof,
        name="Firefox Dev",
        data_dir=data_dir,
        platform="linux",
    )
    assert imported_ff.cookie_count == 1
    assert imported_ff.bookmark_count == 1
    assert "cookies" in imported_ff.imported_items
    assert "bookmarks" in imported_ff.imported_items
    assert "preferences" in imported_ff.imported_items

    # A cookie is a login: counted, never copied, and an earlier version's copy goes.
    assert not list(data_dir.rglob("*cookies*"))
    old = Path(imported_ff.profile_dir) / "cookies.json"
    old.write_text("[]", encoding="utf-8")

    listed = bpi.list_imported_profiles(data_dir=data_dir)
    assert {p.id for p in listed} == {imported_chrome.id, imported_ff.id}
    assert not old.exists()

    assert bpi.delete_imported_profile(imported_chrome.id, data_dir=data_dir) is True
    assert bpi.delete_imported_profile(imported_chrome.id, data_dir=data_dir) is False
    assert [p.id for p in bpi.list_imported_profiles(data_dir=data_dir)] == [imported_ff.id]

    with pytest.raises(ValueError):
        bpi.delete_imported_profile("../escape", data_dir=data_dir)


def test_an_agent_with_the_control_key_imports_no_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    from dodaios.app_actions.catalog import build_catalog

    monkeypatch.setattr(control_key, "verify_control_key", lambda key: key == "canary-key")
    monkeypatch.setattr(
        browser_import_routes,
        "discover_external_profiles",
        lambda: pytest.fail("read the browser's profiles"),
    )
    app = FastAPI()
    app.include_router(browser_import_router)
    app.add_middleware(caller_gate)
    client = TestClient(app)
    client.cookies.clear()  # the suite signs every TestClient in as the person
    answer = client.post(
        "/api/agentic-ide/browser/profiles/import",
        json={"browser": "firefox", "source_path": "/x"},
        headers={"Authorization": "Bearer canary-key"},
    )
    assert answer.status_code == 403
    offered = {(entry.method, entry.path) for entry in build_catalog(app.openapi()).values()}
    assert ("POST", "/api/agentic-ide/browser/profiles/import") not in offered
    assert offered  # control: the other routes are


def test_browser_import_routes_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _, ff_prof = _make_firefox_tree(tmp_path / "Roaming")
    fake_ext = bpi.ExternalBrowserProfile(
        id="firefox-default-12345678",
        browser="firefox",
        browser_label="Mozilla Firefox",
        profile_name=ff_prof.name,
        display_name="default-release",
        path=str(ff_prof),
        platform_note=bpi.platform_note_for("firefox", "linux"),
    )

    monkeypatch.setattr(bpi, "DATA_DIR", data_dir)
    monkeypatch.setattr(
        "dodaios.ui.web.browser_import_routes.discover_external_profiles",
        lambda: [fake_ext],
    )

    app = FastAPI()
    app.include_router(browser_import_router)
    client = TestClient(app)

    ext_resp = client.get("/api/agentic-ide/browser/external-profiles")
    assert ext_resp.status_code == 200
    assert len(ext_resp.json()["profiles"]) == 1

    for browser, source in (("chrome", ff_prof), ("firefox", tmp_path)):
        refused = client.post(
            "/api/agentic-ide/browser/profiles/import",
            json={"browser": browser, "source_path": str(source)},
        )
        assert refused.status_code == 400
        assert not bpi.list_imported_profiles(data_dir=data_dir)

    imp_resp = client.post(
        "/api/agentic-ide/browser/profiles/import",
        json={"browser": "firefox", "source_path": str(ff_prof), "name": "Imported FF"},
    )
    assert imp_resp.status_code == 200
    profile_id = imp_resp.json()["profile"]["id"]
    assert imp_resp.json()["profile"]["name"] == "Imported FF"
    assert "imported" not in profile_id

    list_resp = client.get("/api/agentic-ide/browser/profiles")
    assert list_resp.status_code == 200
    assert [p["id"] for p in list_resp.json()["profiles"]] == [profile_id]

    del_resp = client.delete(f"/api/agentic-ide/browser/profiles/{profile_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] == profile_id

    not_found = client.delete(f"/api/agentic-ide/browser/profiles/{profile_id}")
    assert not_found.status_code == 404

    bad_browser = client.post(
        "/api/agentic-ide/browser/profiles/import",
        json={"browser": "netscape", "source_path": str(ff_prof)},
    )
    assert bad_browser.status_code == 400


def test_profile_removal_requires_a_matching_manifest(tmp_path: Path) -> None:
    folder = tmp_path / bpi.PROFILES_DIR_NAME / "kept"
    folder.mkdir(parents=True)
    manifest = folder / "manifest.json"
    manifest.write_text('{"id":"unrelated"}', encoding="utf-8")
    with pytest.raises(ValueError, match="manifest"):
        bpi.delete_imported_profile("kept", data_dir=tmp_path)
    assert manifest.exists()
