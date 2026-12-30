"""Review concurrency, trust, and explicit acceptance using disposable app processes."""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from dodaios.agentic_ide import github_link
from scripts import merge_consent
from scripts.previews import center, runtime
from scripts.previews.pool import Pool
from scripts.previews.repository import check_identity

HEAD = "a" * 40


class Origin:
    slug = "org/repo"

    def __init__(self):
        self.head = HEAD

    def facts(self, number, head):
        if self.head != head:
            raise ValueError("changed")
        return {
            "title": "Button",
            "head": {"ref": f"agent/{number}"},
            "body": f"Dev-UI: {head} clicked",
            "draft": True,
        }

    verify = facts

    def ui_change(self, number):
        return False


class Process:
    def poll(self):
        return None


def wait(fn):
    limit = time.monotonic() + 5
    while not fn():
        assert time.monotonic() < limit
        time.sleep(0.01)


@pytest.fixture
def pool(tmp_path, monkeypatch):
    def boot(repo, items, profile, slot, cancel, *, mode):
        return Process(), f"http://127.0.0.1:{15000 + slot}/"

    monkeypatch.setattr(runtime, "boot", boot)
    monkeypatch.setattr(runtime, "stop", lambda proc: None)
    pool = Pool(Origin(), tmp_path)
    pool.repo.path = tmp_path
    yield pool
    for job in pool.jobs.values():
        job["cancel"].set()
    for queue in pool.queues:
        queue.shutdown(wait=True)


def ready(pool, n):
    key = pool.register(n, HEAD, "Agent " + str(n), "settings")
    pool.launch([key], False, mode="browser")
    wait(lambda: pool.jobs[key]["state"] == "running")
    pool.complete(key, "Tried the button")
    pool.checked(key)
    wait(lambda: pool.jobs[key]["state"] == "stopped")
    return key


def test_three_agents_queue_a_fourth_while_owner_has_an_independent_slot(pool):
    review = ready(pool, 10)
    keys = [pool.register(i, HEAD, str(i), "chats") for i in range(1, 5)]
    for key in keys:
        pool.launch([key], False, mode="browser")
    wait(lambda: len(pool.taken) == 3)
    assert pool.jobs[keys[3]]["state"] == "queued"
    session = pool.launch([review], True, mode="browser")
    wait(lambda: pool.jobs["personal"]["state"] == "running")
    assert pool.taken == {0, 1, 2, 3}
    with pytest.raises(ValueError, match="invalid"):
        center.agent_call(pool, dict(action="stop", key="personal", id=session))
    pool.complete(keys[0], "verified")
    wait(lambda: pool.jobs[keys[3]]["state"] == "running")
    assert pool.jobs["personal"]["id"] == session
    assert pool.jobs["personal"]["url"].endswith("?view=settings")


def test_no_agent_evidence_no_personal_test(pool):
    key = pool.register(1, HEAD, "a", "chats")
    pool.rows[key]["ui"] = True
    pool.checked(key)
    assert pool.rows[key]["stage"] == "verified"
    with pytest.raises(ValueError, match="checks"):
        pool.launch([key], True, mode="browser")


def test_open_and_personal_acceptance_are_required_for_the_exact_revision(pool, monkeypatch):
    commands = []
    monkeypatch.setattr("scripts.previews.pool.command", lambda path, *args: commands.append(args))
    pool.repo.path = pool.root
    key = ready(pool, 1)
    session = pool.launch([key], True, mode="browser")
    wait(lambda: pool.jobs["personal"]["state"] == "running")
    with pytest.raises(ValueError):
        pool.action("accept", key, session, HEAD)
    pool.action("open", key, session)
    with pytest.raises(ValueError):
        pool.action("approve", key, session, HEAD)
    pool.action("accept", key, session, HEAD)
    with pytest.raises(ValueError):
        pool.action("approve", key, session, "b" * 40)
    pool.repo.head = "b" * 40
    with pytest.raises(ValueError, match="changed"):
        pool.action("approve", key, session, HEAD)
    assert commands == []
    pool.repo.head = HEAD
    pool.action("approve", key, session, HEAD)
    assert commands[-1][-2:] == ("--match-head-commit", HEAD)
    assert pool.rows[key]["stage"] == "approved"
    grant = merge_consent.lookup(pool.root / ".git", pool.repo.slug, 1, "agent/1", HEAD)
    assert grant and grant.source == "review"


def test_merge_click_approves_only_the_ready_revision_it_names(pool, monkeypatch):
    commands = []
    monkeypatch.setattr("scripts.previews.pool.command", lambda path, *args: commands.append(args))
    waiting = pool.register(2, HEAD, "Waiting", "chats")
    with pytest.raises(ValueError, match="changed"):
        center.user_call(pool, dict(action="merge", key=waiting, body=HEAD))
    key = ready(pool, 1)
    with pytest.raises(ValueError, match="changed"):
        center.user_call(pool, dict(action="merge", key=key, body="b" * 40))
    with pytest.raises(ValueError, match="changed"):
        center.user_call(pool, dict(action="merge", key=key))
    pool.repo.head = "b" * 40
    with pytest.raises(ValueError, match="changed"):
        center.user_call(pool, dict(action="merge", key=key, body=HEAD))
    assert commands == [] and pool.rows[key]["stage"] == "ready"
    assert not merge_consent.lookup(pool.root / ".git", pool.repo.slug, 1, "agent/1", HEAD)
    pool.repo.head = HEAD
    assert pool.jobs.get("personal") is None
    center.user_call(pool, dict(action="merge", key=key, body=HEAD))
    assert commands[-1][:3] == ("gh", "pr", "merge")
    assert commands[-1][-2:] == ("--match-head-commit", HEAD)
    assert pool.rows[key]["stage"] == "approved"
    grant = merge_consent.lookup(pool.root / ".git", pool.repo.slug, 1, "agent/1", HEAD)
    assert grant and grant.source == "review"
    with pytest.raises(ValueError, match="changed"):
        center.user_call(pool, dict(action="merge", key=key, body=HEAD))
    with pytest.raises(ValueError, match="invalid"):
        center.agent_call(pool, dict(action="merge", key=key, body=HEAD))


def test_merge_click_needs_the_agents_evidence_for_a_ui_change(pool, monkeypatch):
    commands = []
    monkeypatch.setattr("scripts.previews.pool.command", lambda path, *args: commands.append(args))
    key = ready(pool, 3)
    pool.rows[key]["ui"] = True
    with pytest.raises(ValueError, match="PNGs for a UI change"):
        center.user_call(pool, dict(action="merge", key=key, body=HEAD))
    assert commands == [] and pool.rows[key]["stage"] == "ready"


def test_feedback_and_new_commit_revoke_approval(pool):
    key = ready(pool, 1)
    session = pool.launch([key], True, mode="browser")
    wait(lambda: pool.jobs["personal"]["state"] == "running")
    pool.action("open", key, session)
    pool.action("accept", key, session, HEAD)
    merge_consent.grant(pool.root / ".git", pool.repo.slug, 1, "agent/1", HEAD, "chat")
    pool.action("feedback", key, session, "Smaller")
    assert not merge_consent.lookup(pool.root / ".git", pool.repo.slug, 1, "agent/1", HEAD)
    assert pool.rows[key]["accepted"] is False
    pool.repo.head = "b" * 40
    new = pool.register(1, pool.repo.head, "a", "chats")
    assert pool.rows[key]["stage"] == "stale"
    assert pool.rows[new]["stage"] == "checking"
    assert not pool.rows[new].get("accepted")
    with pytest.raises(ValueError):
        pool.action("approve", key, session, HEAD)


def test_combined_test_never_approves_or_replaces_personal_session(pool):
    keys = [ready(pool, 1), ready(pool, 2)]
    session = pool.launch(keys, True, mode="browser")
    wait(lambda: pool.jobs["personal"]["state"] == "running")
    with pytest.raises(ValueError, match="busy"):
        pool.launch([keys[1]], True, mode="browser")
    with pytest.raises(ValueError):
        pool.action("accept", keys[0], session, HEAD)


def test_trust_and_request_boundaries():
    facts = dict(
        state="open",
        base={"ref": "main"},
        author_association="MEMBER",
        head={"sha": HEAD, "ref": "agent/task", "repo": {"full_name": "org/repo"}},
    )
    check_identity(facts, "org/repo", HEAD)
    with pytest.raises(ValueError):
        check_identity(facts, "another/repo", HEAD)
    with pytest.raises(ValueError):
        check_identity(facts, "org/repo", "b" * 40)
    host = center.URL.removeprefix("http://")
    assert center.permitted(center.URL, host, "review", "user")
    assert not center.permitted("https://example.com", host, "review", "user")
    assert not center.permitted(center.URL, host, "review", "agent")
    assert not center.permitted("", "elsewhere", "review", "agent")


def test_environment_and_badge_are_isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_PROVIDER_SECRET", "never inherited")
    env = runtime.environment(tmp_path / "one", 1)
    other = runtime.environment(tmp_path / "two", 2)
    assert env["JARVIS_INSTANCE"] == "dev" and "TEST_PROVIDER_SECRET" not in env
    for key in ("HOME", "JARVIS_CONFIG", "JARVIS_DATA_DIR", "DODAIOS_PREVIEW_SLOT"):
        assert env[key] != other[key]
    page = tmp_path / "index.html"
    page.write_text("<head></head><body></body>", encoding="utf-8")
    runtime.stamp(page, [dict(number=9, head=HEAD, title="Example", agent="Display <script>")])
    body = page.read_text(encoding="utf-8")
    assert "<body></body>" in body and "<aside" not in body
    assert "&lt;script&gt;" in body and "#9" in body and "Display" in body
    strings = json.loads(
        (Path(center.__file__).parent / "locales/reviews.json").read_text(encoding="utf-8")
    )
    assert set(strings) == {"en", "de", "es", "pt", "zh"}
    assert all(value.keys() == strings["en"].keys() for value in strings.values())


def test_ui_photos_are_required_deduplicated_and_bound_to_the_revision(pool, tmp_path):
    import io

    from PIL import Image

    from scripts.previews import screens

    assert screens.needs_images(["dodaios/ui/web/frontend/src/App.tsx"])
    assert not screens.needs_images(["docs/ci-pipeline.md"])
    key = pool.register(5, HEAD, "Gallery", "settings")
    pool.rows[key]["ui"] = True
    pool.checked(key)
    pool.launch([key], False, mode="browser")
    wait(lambda: pool.jobs[key]["state"] == "running")
    with pytest.raises(ValueError):
        pool.complete(key, "checked", [])
    directory = screens.folder(tmp_path, key)
    directory.mkdir(parents=True)
    photos = []
    for color in ("red", "blue"):
        stream = io.BytesIO()
        Image.new("RGB", (32, 32), color).save(stream, format="PNG")
        data = stream.getvalue()
        digest = screens.check_png(data)
        (directory / (digest + ".png")).write_bytes(data)
        photos.append(dict(caption=color, digest=digest))
    with pytest.raises(ValueError):
        pool.complete(key, "checked", photos[:1] * 2)
    with pytest.raises(ValueError):
        screens.read(tmp_path, key, "../../other")
    with pytest.raises(ValueError):
        screens.check_png(b"not an image")
    with pytest.raises(OSError):
        screens.read(tmp_path, "5-" + "b" * 40, photos[0]["digest"])
    pool.complete(key, "checked", photos)
    assert pool.rows[key]["stage"] == "ready"
    assert pool.rows[key]["photos"] == photos


@pytest.mark.parametrize("number", [None, True, 0, -1, 1.5, "7", 2**31, ["7"]])
def test_review_registration_rejects_non_pr_numbers_before_lookup(pool, number):
    with pytest.raises(ValueError, match="number"):
        center.agent_call(pool, dict(action="register", number=number))
    assert not pool.rows


def test_screenshot_key_has_a_bounded_decimal_prefix(tmp_path):
    from scripts.previews import screens

    with pytest.raises(ValueError):
        screens.folder(tmp_path, "1" * 12000 + "-" + HEAD)


def test_profile_opens_the_feature_without_claiming_terms_or_affecting_other_slots(tmp_path):
    from dodaios.setup import state

    runtime.seed_profile(tmp_path / "agent", "settings")
    runtime.seed_profile(tmp_path / "other", "onboarding")
    path = tmp_path / "agent" / "data" / "setup_state.json"
    assert state.is_onboarding_complete(path)
    assert not state.is_first_conversation_due(path)
    assert not any("terms" in name for name in state.load_setup_state(path))
    assert not (tmp_path / "other" / "data" / "setup_state.json").exists()


def test_boot_adoption_isolates_provider_access_and_auxiliary_ports(tmp_path, monkeypatch):
    from dodaios.core import config
    from dodaios.core.env_prefix import adopt_environment

    env = runtime.environment(tmp_path / "profile", 2)
    env["DODAIOS_PREVIEW_PROJECT"] = "example"
    adopt_environment(env)
    for name in ("JARVIS_PREVIEW_SLOT", "JARVIS_PREVIEW_PROJECT", "JARVIS_INSTANCE"):
        monkeypatch.setenv(name, env[name])
    assert (
        config.refresh_persisted_env_from_user_registry(
            keys=("SAMPLE",), read=lambda _: "test-only"
        )
        == {}
    )
    monkeypatch.setattr(config, "_ensure_keyring_backend", lambda: pytest.fail("shared account"))
    assert config.get_secret("example") is None
    assert not config.set_secret("example", "test-only")
    assert not config.delete_secret("example")
    data = config._apply_instance_overrides({})
    assert data["mcp_server"]["http_port"] == 47822 + 400
    assert data["telemetry"]["metrics_port"] == 9090 + 400


def test_desktop_slot_uses_dev_launcher_and_pinned_window_title(monkeypatch, tmp_path):
    from dodaios.core.instance import current_instance

    monkeypatch.setattr(runtime, "desktop_available", lambda: True)
    items = [dict(number=123, agent="Settings", view="settings")]
    env = runtime.environment(tmp_path / "profile", 2)
    assert runtime.native_launch(tmp_path, items, 2, env) == ["--instance", "dev"]
    personal = runtime.environment(tmp_path / "personal", 0)
    assert runtime.native_launch(tmp_path, items, 0, personal) == ["--instance", "dev"]
    assert personal["JARVIS_PREVIEW_VIEW"] == "chats"
    assert "#123" in personal["JARVIS_PREVIEW_CAPTION"]
    for key in ("JARVIS_INSTANCE", "JARVIS_PREVIEW_CAPTION", "JARVIS_PREVIEW_VIEW"):
        monkeypatch.setenv(key, env[key])
    monkeypatch.setenv("JARVIS_PREVIEW_SLOT", "2")
    identity = current_instance()
    assert "#123" in identity.display_name and "Agent 2" in identity.display_name
    assert identity.preview_url("http://localhost:9000") == "http://localhost:9000/?view=settings"
    monkeypatch.setenv("JARVIS_INSTANCE", "default")
    assert "#123" not in current_instance().display_name
    monkeypatch.setattr(runtime, "desktop_available", lambda: False)
    with pytest.raises(ValueError, match="display"):
        runtime.native_launch(tmp_path, items, 2, env)


def test_previous_agents_cannot_start_a_preview_implicitly(pool):
    key = pool.register(7, HEAD, "No launch", "chats")
    pool.checked(key)
    assert pool.rows[key]["stage"] == "ready"
    assert pool.jobs == {}
    with pytest.raises(ValueError, match="explicit"):
        center.agent_call(pool, dict(action="start", key=key))
    with pytest.raises(ValueError, match="explicit"):
        center.user_call(pool, dict(action="test", keys=[key]))
    assert pool.jobs == {}


def test_browser_proof_works_without_a_preview_process(pool):
    from PIL import Image

    from scripts.previews import screens

    key = pool.register(8, HEAD, "Browser", "settings")
    pool.rows[key]["ui"] = True
    pool.checked(key)
    directory = screens.folder(pool.root, key)
    directory.mkdir(parents=True)
    photos = []
    for color in ("red", "blue"):
        import io

        stream = io.BytesIO()
        Image.new("RGB", (12, 12), color).save(stream, format="PNG")
        raw = stream.getvalue()
        digest = screens.check_png(raw)
        (directory / (digest + ".png")).write_bytes(raw)
        photos.append(dict(caption=color, digest=digest))
    pool.complete(key, "Browser check", photos, browser_proof=True)
    assert pool.jobs == {}
    assert pool.rows[key]["stage"] == "ready"


def test_publish_and_resume_are_passive_even_before_evidence(monkeypatch):
    from types import SimpleNamespace

    from scripts import agent_land
    from scripts.previews import client

    actions = []
    monkeypatch.setattr(agent_land, "_consent", lambda *args: None)
    monkeypatch.setattr(client, "register", lambda *args: "7-" + HEAD)
    monkeypatch.setattr(client, "start", lambda *a, **kw: pytest.fail("Unexpected app launch"))
    monkeypatch.setattr(
        agent_land, "_open_pr_info", lambda branch: {"headRefOid": HEAD, "number": 7}
    )
    monkeypatch.setattr(agent_land, "run", lambda cmd, **kw: SimpleNamespace(stdout=HEAD))
    monkeypatch.setattr(
        agent_land.agent_done_gate.Ctx, "git_out", lambda *a: "https://github.com/org/project"
    )
    monkeypatch.setattr(
        agent_land.pr_checks, "wait_for_checks", lambda f: SimpleNamespace(state="green")
    )

    def report(request):
        actions.append(request["action"])
        return dict(row={"ui": True, "evidence": ""})

    monkeypatch.setattr(center, "request", report)
    assert agent_land._wait_for_head("agent/task") == 7
    assert actions == ["verified"]


def test_a_merge_made_elsewhere_leaves_the_open_list(pool, monkeypatch):
    pulls = {
        1: {"head": {"sha": HEAD}, "merged": True, "merge_commit_sha": "c" * 40, "state": "closed"},
        2: {"head": {"sha": HEAD}, "merged": False, "state": "closed"},
        3: {"head": {"sha": HEAD}, "merged": False, "state": "open"},
        4: {"head": {"sha": "b" * 40}, "merged": False, "state": "open"},
    }
    asked = []

    def read(args):
        number = int(args[1].rsplit("/", 1)[1])
        asked.append(number)
        return {**pulls[number], "title": f"Renamed {number}", "changed_files": 3, "additions": 9}

    pool.repo.read = read
    monkeypatch.setattr(pool, "follow_main", lambda sha: "syncing")
    monkeypatch.setattr("scripts.previews.pool.desk.agents", lambda *args: [])
    keys = {n: pool.register(n, HEAD, str(n), "chats") for n in pulls}
    for key in keys.values():
        pool.checked(key)
    center.user_call(pool, dict(action="sync"))
    wait(lambda: pool.rows[keys[4]]["stage"] == "stale")
    stages = {n: (pool.rows[k]["stage"], bool(pool.rows[k].get("merged"))) for n, k in keys.items()}
    assert stages == {
        1: ("syncing", True),
        2: ("closed", False),
        3: ("ready", False),
        4: ("stale", False),
    }
    described = pool.snapshot()
    assert described["repo"] == "org/repo"
    assert described["rows"][keys[3]]["title"] == "Renamed 3"
    assert described["rows"][keys[3]]["size"] == [3, 9, 0]
    assert described["rows"][keys[3]]["by"] == []
    with pytest.raises(ValueError, match="changed"):
        center.user_call(pool, dict(action="merge", key=keys[2], body=HEAD))
    asked.clear()
    pool.refresh(spacing=3600)
    assert asked == []
    pool.refreshing.acquire()
    try:
        pool.refresh()
        assert asked == []
    finally:
        pool.refreshing.release()
    pool.refresh()
    assert sorted(asked) == [1, 3]


def test_agent_link_shows_only_a_thread_the_app_named_for_the_pull_request(pool, monkeypatch):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from scripts import dev_preview

    seen = []
    agent = {"thread": "session-1", "title": "Fix it", "name": "Runner", "model": "m-1"}
    named = [[], [], [agent]]

    class App(BaseHTTPRequestHandler):
        def answer(self, data):
            body = json.dumps(data).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            seen.append(("GET", self.path, None))
            self.answer({"agents": named.pop(0), "body": "not kept"})

        def do_POST(self):
            # The app refuses a write that does not carry its own origin.
            assert self.headers["Origin"] == f"http://127.0.0.1:{app.server_port}"
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append(("POST", self.path, json.loads(body) if body else None))
            self.answer({"ok": True})

        def log_message(self, *args):
            return

    app = ThreadingHTTPServer(("127.0.0.1", 0), App)
    threading.Thread(target=app.serve_forever, daemon=True).start()
    try:
        key = pool.register(9, HEAD, "Agent", "chats")
        monkeypatch.setattr(dev_preview, "_read_meta", lambda path: {})
        with pytest.raises(ValueError, match="noapp"):
            center.user_call(pool, dict(action="agent", key=key))
        monkeypatch.setattr(dev_preview, "_read_meta", lambda path: {"port": app.server_port})
        assert center.user_call(pool, dict(action="who", key=key)) == {"by": []}
        with pytest.raises(ValueError, match="nothread"):
            center.user_call(pool, dict(action="agent", key=key, thread="session-1"))
        lookup = "/api/agentic-ide/git/github/review/detail?repo=org%2Frepo&number=9"
        assert seen == [("GET", lookup, None)] * 2
        seen.clear()
        assert center.user_call(pool, dict(action="agent", key=key, thread="someone-else")) == {}
        show = dict(section="agentic-ide", target="thread", target_id="session-1")
        assert seen == [
            ("GET", lookup, None),
            ("POST", "/api/v1/invoke", dict(action="ui.navigate", params=show)),
            ("POST", "/api/window/focus", None),
        ]
        assert pool.snapshot()["rows"][key]["by"] == [agent]
        seen.clear()
        center.user_call(pool, dict(action="agent", key=key, thread="session-1"))
        assert [call[:2] for call in seen] == [
            ("POST", "/api/v1/invoke"),
            ("POST", "/api/window/focus"),
        ]
        with pytest.raises(ValueError, match="invalid"):
            center.agent_call(pool, dict(action="agent", key=key))
    finally:
        app.shutdown()
        app.server_close()


PERSONS_BUS = "unix:path=/run/user/1000/bus"


@pytest.fixture
def signed_in_cli(monkeypatch):
    """`gh auth token` answers from the OS keyring, whatever HOME is."""
    monkeypatch.setattr(github_link, "_gh_cached", None)
    monkeypatch.setattr(github_link, "_app_token", lambda: None)
    monkeypatch.setattr(github_link.shutil, "which", lambda _name: "gh")
    monkeypatch.setattr(
        github_link.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="canary\n"),
    )


def test_the_persons_own_app_uses_the_github_cli_login(monkeypatch, signed_in_cli):
    monkeypatch.delenv("JARVIS_PREVIEW_SLOT", raising=False)
    assert github_link.credential().source == "gh"


@pytest.mark.parametrize("slot", ["0", "1", "3"])
def test_a_preview_slot_never_uses_the_github_cli_login(monkeypatch, signed_in_cli, slot):
    monkeypatch.setenv("JARVIS_PREVIEW_SLOT", slot)
    assert github_link.credential() is None


@pytest.mark.parametrize("desktop", [False, True])
def test_the_preview_environment_shuts_the_github_cli_out_of_the_keyring(
    monkeypatch, tmp_path, desktop
):
    # `gh` finds the keyring without HOME or any variable. Only a token variable
    # (it wins over the keyring) or another bus address (Linux) keeps it out.
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", PERSONS_BUS)
    monkeypatch.setattr(runtime, "desktop_available", lambda: True)
    env = runtime.environment(tmp_path / "builder", 1)
    if desktop:
        items = [dict(number=1, agent="Example", view="chats")]
        runtime.native_launch(tmp_path, items, 1, env)
    assert env.get("GH_TOKEN") or env.get("DBUS_SESSION_BUS_ADDRESS") not in (None, PERSONS_BUS)


@pytest.mark.parametrize("slot", ["", "2"])
def test_a_preview_leaves_the_persons_windows_account_alone(monkeypatch, slot):
    """Neither the User variables in the registry nor the real browser profiles."""
    from dodaios.core import config_writer
    from dodaios.platform import user_dirs

    written = []
    monkeypatch.setenv("JARVIS_PREVIEW_SLOT", slot)
    monkeypatch.setenv("JARVIS__BRAIN__PRIMARY", "before")
    monkeypatch.setattr(config_writer, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(config_writer, "_set_user_env_var_winreg", lambda *a: written.append(a))
    config_writer._set_user_env_var("JARVIS__BRAIN__PRIMARY", "after")
    monkeypatch.setattr(user_dirs, "os", SimpleNamespace(name="nt", environ=user_dirs.os.environ))
    monkeypatch.setattr(user_dirs, "windows_known_folder", lambda _id: "C:/person")

    assert bool(written) is not bool(slot)
    assert user_dirs.real_local_app_data() == (None if slot else "C:/person")
