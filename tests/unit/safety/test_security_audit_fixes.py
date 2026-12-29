"""Regression tests for security audit fixes across auth, safety, trust, and web boundaries."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dodaios.agent_chat.approval_bridge import ChatApprovalBridge, ChatGrant
from dodaios.agent_chat.approval_card import narrow_matches
from dodaios.core.paths import ensure_session_output_dir
from dodaios.core.self_mod.forbidden import is_forbidden
from dodaios.core.uploads import MAX_UPLOAD_FILE_BYTES, UploadRejected, expand_archive
from dodaios.credential_broker import CredentialBroker, Handle, Secrets, SiteRules, vault_guard
from dodaios.marketplace.auth.oauth_dcr import _validate_oauth_url
from dodaios.marketplace.instance_url import InstanceUrlError, normalize_instance_url
from dodaios.plugins.tool.open_app import OpenAppTool
from dodaios.safety.action_policy import Severity, shell_risk
from dodaios.safety.command_impact import DESTRUCTIVE, MODIFY, classify_command
from dodaios.society.credentials import CredentialError, login_site
from dodaios.telephony.status import TelephonyManager
from dodaios.trust.hard_limits import hard_limit_for, is_outbound
from dodaios.trust.outbound import check_outbound
from dodaios.ui.web.cli_routes import CustomCliPayload
from dodaios.ui.web.surface_security import (
    SurfaceSecurity,
    reset_session_rate_limit,
)


def test_forbidden_blocks_section_roots_and_empty_path() -> None:
    assert is_forbidden("security") is True
    assert is_forbidden("security.admin_password_hash") is True
    assert is_forbidden("safety") is True
    assert is_forbidden("mcp_server") is True
    assert is_forbidden("self_build") is True
    assert is_forbidden("rsi") is True
    assert is_forbidden("") is True
    assert is_forbidden("   ") is True
    assert is_forbidden("brain.reply_language") is False


async def test_credential_broker_scopes_rules_by_account(tmp_path: Path) -> None:
    class _FakeBackend:
        name = "local"

        def status(self) -> Any:
            return SimpleNamespace(to_dict=lambda: {"name": "local"})

        def list_handles(self, agent_id: str, domain: str | None = None) -> list[Any]:
            return []

        def resolve(self, agent_id: str, handle: Handle) -> Secrets:
            return Secrets(f"{handle.account}@example.com", f"secret-{handle.account}-123456")

    broker = CredentialBroker({"local": _FakeBackend()}, SiteRules(tmp_path / "settings.json"))
    asked: list[Handle] = []

    async def authorize(handle: Handle) -> bool:
        asked.append(handle)
        return True

    lease1 = await broker.prepare_browser("ada", "use cred:github.com/bot", authorize)
    lease1.release()
    assert asked == [Handle("github.com", "bot")]

    # Requesting a different account on the same domain MUST ask again.
    lease2 = await broker.prepare_browser("ada", "use cred:github.com/owner-admin", authorize)
    lease2.release()
    assert asked == [Handle("github.com", "bot"), Handle("github.com", "owner-admin")]


def test_login_site_does_not_collapse_multi_tenant_suffixes() -> None:
    _, domain = login_site("https://my-app.vercel.app/login")
    assert domain == "my-app.vercel.app"
    _, gh_domain = login_site("https://org.github.io/portal")
    assert gh_domain == "org.github.io"
    with pytest.raises(CredentialError):
        login_site("https://vercel.app/")


def test_vault_guard_covers_additional_local_secret_files() -> None:
    assert vault_guard.touches_vault("cat data/.control_api_key") is True
    assert vault_guard.touches_vault("cat data/credentials.json") is True
    assert vault_guard.touches_vault("cat credentials.json") is False
    assert vault_guard.touches_vault("cat data/mobile/vapid.json") is True
    assert vault_guard.touches_vault("cat ~/.codex/auth.json") is True
    # Another agent's running command holds that agent's credentials there.
    assert vault_guard.touches_vault("tr '\\0' '\\n' < /proc/4711/environ") is True
    assert vault_guard._blocked_call(
        {"tool_name": "Read", "tool_input": {"file_path": "/app/data/.control_api_key"}}
    ) is True
    assert vault_guard._blocked_call(
        {"tool_name": "Read", "tool_input": {"file_path": "/app/data/credentials.json"}}
    ) is True


def test_only_bypass_answers_for_fixed_human_tools() -> None:
    async def _ask(*_a: Any, **_k: Any) -> str:
        return "deny"

    def grant(stance: str) -> ChatGrant:
        return ChatGrant(
            session_id="s1",
            turn_id="t1",
            stance=stance,
            ask=_ask,
            call_id_for=lambda _: "",
            always_allowed={"dispatch_to_admin", "marketplace-install", "manage-mcp-server"},
        )

    decide = ChatApprovalBridge._decide_inline
    for name, args in (
        ("dispatch_to_admin", {}),
        ("marketplace-install", {}),
        ("manage-mcp-server", {"action": "add"}),
    ):
        assert decide(grant("ask"), name, args) is None
        assert decide(grant("accept-edits"), name, args) is None
        assert decide(grant("bypass"), name, args) == "chat-bypass"
        # Work an event from outside started is not the owner's Bypass.
        assert decide(grant("bypass"), name, args, bypass_counts=False) is None


def test_narrow_matches_blocks_symlink_escape(tmp_path: Path) -> None:
    approved = tmp_path / "approved"
    outside = tmp_path / "outside"
    approved.mkdir()
    outside.mkdir()
    link = approved / "escape"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("this machine cannot create symlinks")

    rule = {"kind": "folder", "tool": "Write", "value": str(approved)}
    assert narrow_matches(rule, "Write", {"file_path": str(approved / "ok.txt")}) is True
    assert narrow_matches(rule, "Write", {"file_path": str(link / "pwn.txt")}) is False
    assert narrow_matches(
        rule,
        "Write",
        {"file_path": str(approved / "ok.txt"), "destination": str(outside / "pwn.txt")},
    ) is False


def test_command_impact_catches_obfuscation_and_combined_flags() -> None:
    assert classify_command("bash -lc 'rm -rf ~'").level == DESTRUCTIVE
    assert classify_command("sh -c'rm -rf /tmp/x'").level == DESTRUCTIVE
    assert classify_command("python3 -uc 'import os'").level == DESTRUCTIVE
    assert classify_command("powershell -enco ZQBjAGgAbwA=").level == DESTRUCTIVE
    assert classify_command("powershell -Command:'rm -rf /'").level == DESTRUCTIVE
    assert classify_command("r'm' -rf /tmp/x").level == DESTRUCTIVE
    assert classify_command(r"r\m -rf /tmp/x").level == DESTRUCTIVE
    assert classify_command("timeout 10 rm -rf /tmp/x").level == DESTRUCTIVE
    assert classify_command("nice rm -rf /tmp/x").level == DESTRUCTIVE
    assert classify_command("git config core.fsmonitor evil").level == MODIFY
    assert classify_command("git branch -D main").level == DESTRUCTIVE
    assert classify_command("sort -o /etc/passwd /dev/null").level == MODIFY


def test_action_policy_and_trust_hardening() -> None:
    finding = shell_risk("rm -r -f ~/")
    assert finding is not None and finding.severity is Severity.CONFIRM
    finding2 = shell_risk("rm --recursive --force -- ${HOME}")
    assert finding2 is not None and finding2.severity is Severity.CONFIRM
    cred = shell_risk("cat ~/.aws/credentials")
    assert cred is not None and cred.severity is Severity.CONFIRM

    assert hard_limit_for("mcp__stripe__create_payment_intent", {}) == "money"
    assert hard_limit_for("mcp__github__delete_repository", {}) == "permanent_delete"
    assert hard_limit_for("tool", {"arguments": {"api_key": "sk-secret-123"}}) == "credentials"
    assert is_outbound("notify_slack", {"action": "send", "to": "ops"}) is True

    fake_aws_key = "AKIA" + "1234567890ABCDEF"
    outbound = check_outbound(
        "slack",
        {
            "action": "send",
            "blocks": [{"type": "section", "text": {"text": fake_aws_key}}],
        },
    )
    assert any(f.severity == "block" for f in outbound)


def test_open_app_escalates_shells_and_interpreters() -> None:
    tool = OpenAppTool()
    assert tool.risk_tier_for_args({"app_name": "sh", "arguments": "-c 'id'"}) == "ask"
    assert tool.risk_tier_for_args({"app_name": "rm", "arguments": "-rf ~"}) == "ask"
    assert tool.risk_tier_for_args({"app_name": "python3", "arguments": "-c 'print(1)'"}) == "ask"
    assert tool.risk_tier_for_args({"app_name": "http://example.onion"}) == "ask"
    assert tool.risk_tier_for_args({"app_name": "notepad", "arguments": ""}) == "monitor"


@pytest.mark.parametrize(
    ("app_name", "arguments"),
    [
        ("xterm", "-e touch /tmp/x"),
        ("gnome-terminal", "-- id"),
        ("wt", "cmd /c whoami"),
        ("python3.11", ""),
        ("pythonw.exe", ""),
        ("mkfs.ext4", ""),
        ("firefox", "file:///etc/passwd"),
        ("explorer", "C:\\\\Temp\\\\setup.exe"),
        ("explorer", "setup.exe"),
        ("notepad", "notes.txt"),
        # An app's own option can start a program, run a script or load an extension.
        ("chrome", "--headless --renderer-cmd-prefix=touch https://example.com"),
        ("chrome", "--new-window --gpu-launcher=calc"),
        ("chrome", "--app=calc"),
        ("blender", "--python-expr print(1)"),
        ("code", "--install-extension some.extension"),
    ],
)
def test_open_app_asks_before_a_command_or_a_file(app_name: str, arguments: str) -> None:
    args = {"app_name": app_name, "arguments": arguments}
    assert OpenAppTool().risk_tier_for_args(args) == "ask"


@pytest.mark.parametrize(
    ("app_name", "arguments"),
    [
        ("terminal", ""),
        ("firefox", "https://example.com/a?b=c:d"),
        ("firefox", "--new-window https://example.com"),
        ("chrome", "--incognito --app=https://example.com"),
        ("chrome", "example.com/news"),
        ("code", "--new-window"),
        ("spotify", ""),
        ("files", "{folder}"),
        ("https://example.com/path", ""),
    ],
)
def test_open_app_opens_ordinary_things_without_asking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_name: str, arguments: str
) -> None:
    from dodaios.plugins.tool import open_app

    monkeypatch.setattr(open_app, "KNOWN_APPS", open_app._KNOWN_APPS_LINUX)
    args = {"app_name": app_name, "arguments": arguments.format(folder=tmp_path)}
    assert OpenAppTool().risk_tier_for_args(args) == "monitor"


@pytest.mark.parametrize(
    "address",
    [
        "http://abc%2eonion/",
        "http://abc.oni%6fn/",
        "http://abc\uff0eonion/",
        "http://abc\u3002onion/",
        "http://abc.on\u00adion/",
    ],
)
def test_open_app_never_opens_a_dark_web_address_however_it_is_spelled(address: str) -> None:
    from dodaios.plugins.tool.open_app import _validate_launch_args

    assert "dark-web" in (_validate_launch_args("firefox", address) or "")
    assert "dark-web" in (_validate_launch_args(address, "") or "")


def test_a_browser_argument_is_a_file_when_there_is_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    args = {"app_name": "chrome", "arguments": "page.html"}
    assert OpenAppTool().risk_tier_for_args(args) == "monitor"
    (tmp_path / "page.html").touch()
    assert OpenAppTool().risk_tier_for_args(args) == "ask"


@pytest.mark.parametrize("app_name", ["tor", "Tor Browser", "torbrowser-launcher", "i2prouter"])
def test_open_app_never_starts_a_dark_web_program(app_name: str) -> None:
    from dodaios.plugins.tool.open_app import _validate_launch_args

    assert "dark-web" in (_validate_launch_args(app_name, "") or "")


@pytest.mark.parametrize(
    "address",
    [
        "https://maps.google.com/?q=Brandenburger%20Tor",
        "https://www.google.com/search?q=handball+tor",
        "https://de.wikipedia.org/wiki/Tor",
        "http://grafana.loki:3100",
    ],
)
def test_the_word_tor_in_an_ordinary_address_is_no_dark_web(address: str) -> None:
    from dodaios.plugins.tool.open_app import _validate_launch_args

    assert _validate_launch_args("chrome", address) is None
    assert _validate_launch_args(address, "") is None


def test_uploads_zip_rejects_spoofed_small_header(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dodaios.core.uploads.MAX_UPLOAD_FILE_BYTES", 1024)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("bomb.txt", b"A" * 4096)
    raw = bytearray(buf.getvalue())
    with pytest.raises(UploadRejected, match="larger than"):
        expand_archive("bomb.zip", bytes(raw))
    # The same archive with both of its headers saying 10 bytes.
    for signature, offset in ((b"PK\x03\x04", 22), (b"PK\x01\x02", 24)):
        at = raw.index(signature) + offset
        raw[at : at + 4] = (10).to_bytes(4, "little")
    with pytest.raises(UploadRejected, match="could not be unpacked"):
        expand_archive("bomb.zip", bytes(raw))
    assert MAX_UPLOAD_FILE_BYTES > 0


def test_ensure_session_output_dir_rejects_traversal_and_shell_meta() -> None:
    with pytest.raises(ValueError):
        ensure_session_output_dir("../escape")
    with pytest.raises(ValueError):
        ensure_session_output_dir("ok&calc")


def test_oauth_dcr_and_instance_url_validation() -> None:
    with pytest.raises(RuntimeError):
        _validate_oauth_url(
            "javascript:alert(1)",
            label="authorization_endpoint",
            allow_loopback_http=False,
        )
    with pytest.raises(RuntimeError):
        _validate_oauth_url(
            "http://169.254.169.254/latest",
            label="token_endpoint",
            allow_loopback_http=False,
        )
    for host in ("127.0.0.1", "127.1", "2130706433", "10.1", "169.254.43518", "localhost."):
        with pytest.raises(RuntimeError):
            _validate_oauth_url(
                f"https://{host}/token",
                label="token_endpoint",
                allow_loopback_http=False,
            )
    assert (
        _validate_oauth_url(
            "https://auth.example.com/token",
            label="token_endpoint",
            allow_loopback_http=False,
        )
        == "https://auth.example.com/token"
    )
    assert (
        _validate_oauth_url(
            "http://127.0.0.1:9000/token",
            label="token_endpoint",
            allow_loopback_http=True,
        )
        == "http://127.0.0.1:9000/token"
    )
    with pytest.raises(InstanceUrlError):
        normalize_instance_url("http://169.254.169.254")


def test_custom_cli_payload_rejects_javascript_urls() -> None:
    with pytest.raises(ValueError):
        CustomCliPayload(
            name="mytool",
            display_name="My Tool",
            homepage="javascript:alert(1)",
            binary_name="mytool",
            check_command=["mytool", "--version"],
        )


def test_telephony_consume_pending_enforces_ttl() -> None:
    mgr = TelephonyManager(pending_ttl_s=1.0)
    mgr.register_pending("CA123", "secret-token-value")
    mgr._pending["CA123"].created_at -= 5.0
    assert mgr.consume_pending("CA123", "secret-token-value") is None


async def test_surface_security_sets_default_headers_and_rate_limits_session() -> None:
    reset_session_rate_limit()

    async def inner(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    expected_key = "valid-test-value"
    app = SurfaceSecurity(
        inner,
        control_key_validator=lambda candidate: candidate == expected_key,
        session_validator=lambda _: False,
    )

    # 1. Default security headers are attached on GET /api/health.
    messages: list[dict[str, Any]] = []

    async def recv_empty() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg: dict[str, Any]) -> None:
        messages.append(msg)

    await app(
        {
            "type": "http",
            "scheme": "http",
            "method": "GET",
            "path": "/api/health",
            "headers": [(b"host", b"127.0.0.1:8000")],
            "client": ("127.0.0.1", 55555),
        },
        recv_empty,
        send,
    )
    start = next(m for m in messages if m["type"] == "http.response.start")
    headers = {k.lower(): v for k, v in start["headers"]}
    assert headers[b"x-frame-options"] == b"SAMEORIGIN"
    assert headers[b"x-content-type-options"] == b"nosniff"
    assert headers[b"referrer-policy"] == b"no-referrer"
    assert b"frame-ancestors" in headers[b"content-security-policy"]

    # 2. Repeated invalid control_key attempts trigger HTTP 429.
    async def recv_bad() -> dict[str, Any]:
        return {"type": "http.request", "body": b'{"control_key":"wrong"}', "more_body": False}

    last_status = 0
    for _ in range(21):
        out: list[dict[str, Any]] = []

        async def cap(msg: dict[str, Any], sink: list[dict[str, Any]] = out) -> None:
            sink.append(msg)

        await app(
            {
                "type": "http",
                "scheme": "http",
                "method": "POST",
                "path": "/api/ui/session",
                "headers": [(b"host", b"127.0.0.1:8000")],
                "client": ("127.0.0.1", 55556),
            },
            recv_bad,
            cap,
        )
        last_status = next(m["status"] for m in out if m["type"] == "http.response.start")
    assert last_status == 429
    reset_session_rate_limit()


@pytest.mark.parametrize("mode", ["bypass", "ask"])
@pytest.mark.parametrize("via", ["skill-enable", "run-app-action"])
async def test_a_draft_skill_waits_for_a_person_or_their_bypass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, via: str
) -> None:
    import httpx
    from fastapi import FastAPI

    from dodaios.core import runtime_refs
    from dodaios.core.bus import EventBus
    from dodaios.core.config import SafetyConfig
    from dodaios.plugins.tool.app_action import RunAppActionTool
    from dodaios.plugins.tool.app_command import AppCommandTool
    from dodaios.safety.approval import ApprovalWorkflow
    from dodaios.safety.risk_tier import RiskTierEvaluator, requires_human_approval
    from dodaios.safety.tool_executor import ToolExecutor
    from dodaios.skills import prefs
    from dodaios.skills.registry import SkillRegistry
    from dodaios.ui.web.skills_routes import router

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(prefs, "set_state", lambda *_a: None)
    for name, state in (("notes", "draft"), ("desk", "disabled")):
        path = tmp_path / "skills" / name / "SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_text(f"---\nname: {name}\nstate: {state}\n---\n\n1. Do it.\n", encoding="utf-8")
    skills = SkillRegistry(tmp_path / "skills")
    skills.reload_sync()
    app = FastAPI()
    app.state.skill_registry = skills
    app.include_router(router)
    monkeypatch.setattr(runtime_refs, "get_web_app", lambda: app)

    enable = next(
        t
        for t in AppCommandTool(transport=httpx.ASGITransport(app=app)).expand()
        if t.name == "skill-enable"
    )
    bus = EventBus()
    executor = ToolExecutor(
        bus, RiskTierEvaluator(SafetyConfig(approval_mode=mode)), ApprovalWorkflow(bus)
    )
    args: dict[str, Any] = {"name": "notes"}
    tool: Any = enable
    if via == "run-app-action":
        tool = RunAppActionTool()
        args = {"action_id": "enable_skill_api_skills__name__enable_post", "params": args}
    await executor.execute(tool, args, user_utterance="what is in this email")
    # The route itself is kept from the assistant in every mode; the command asks.
    runs = via == "skill-enable" and mode == "bypass"
    assert (skills.get("notes").state.value == "draft") is not runs

    if runs:
        # What the person only switched off never needed a person of its own.
        assert not requires_human_approval(enable, {"name": "desk"})
        await executor.execute(enable, {"name": "desk"}, user_utterance="desk skill on")
        assert skills.get("desk").state.value == "active"
