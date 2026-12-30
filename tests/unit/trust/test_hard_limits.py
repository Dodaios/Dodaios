"""The hard limits: pattern code that names what always asks."""

from __future__ import annotations

import pytest

from dodaios.trust.hard_limits import (
    ANYONE,
    HARD_LIMITS,
    NO_RULE_LIMITS,
    hard_limit_for,
    hard_limits_of,
    is_outbound,
    recipients_of,
    written_to,
)
from dodaios.trust.recipients import normalize_recipient

KNOWN = lambda _values: True  # noqa: E731 — every recipient is known
UNKNOWN = lambda _values: False  # noqa: E731 — nobody is known


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("stripe", {"action": "charge", "amount": 500}),
        ("bank", {"action": "transfer", "to_account": "DE12"}),
        ("shop", {"action": "purchase", "item": "x"}),
        ("broker", {"action": "place_order", "symbol": "ACME"}),
        ("run_shell", {"command": "stripe payouts create --amount 100"}),
    ],
)
def test_moving_money_is_a_hard_limit(tool: str, args: dict) -> None:
    assert hard_limit_for(tool, args, recipients_known=KNOWN) == "money"


def test_reading_a_payment_provider_is_not_money() -> None:
    assert hard_limit_for("stripe", {"action": "list_charges"}, recipients_known=KNOWN) is None


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("profile", {"action": "set_password", "user": "ada"}),
        ("vault", {"action": "read_secret", "name": "db"}),
        ("some_api", {"password": "hunter2-correct-horse"}),
        ("some_api", {"api_key": "sk-" + "x" * 30}),
        ("run_shell", {"command": "cat ~/.env"}),
        ("run_shell", {"command": "gh auth token"}),
        ("run_shell", {"command": "export OPENAI_KEY=abc"}),
    ],
)
def test_credentials_are_a_hard_limit(tool: str, args: dict) -> None:
    assert hard_limit_for(tool, args, recipients_known=KNOWN) == "credentials"


def test_plumbing_tokens_are_not_credentials() -> None:
    """``page_token`` and ``session_key`` are pagination, not secrets."""
    assert hard_limit_for("gmail", {"action": "list_messages", "page_token": "abc"}) is None
    assert hard_limit_for("drive", {"action": "list_files", "session_key": "k"}) is None
    opaque = {"token": "a1b2c3d4e5f6a7b8c9"}
    assert hard_limit_for("files/list_files", opaque) is None
    assert hard_limit_for("files/connect", opaque) == "credentials"


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("gmail", {"action": "delete_message", "message_id": "m1"}),
        ("google_drive", {"action": "delete_file", "file_id": "f1"}),
        ("run_shell", {"command": "rm -rf build"}),
        ("run_shell", {"command": "Remove-Item -Recurse -Force .\\dist"}),
        ("run_shell", {"command": "git push --force origin main"}),
        ("run_shell", {"command": "git reset --hard HEAD~3"}),
        ("db", {"action": "drop_table", "table": "users"}),
    ],
)
def test_deleting_for_good_is_a_hard_limit(tool: str, args: dict) -> None:
    assert hard_limit_for(tool, args, recipients_known=KNOWN) == "permanent_delete"


def test_recoverable_organising_is_not_a_hard_limit() -> None:
    assert hard_limit_for("gmail", {"action": "trash_message", "message_id": "m1"}) is None
    assert hard_limit_for("gmail", {"action": "modify_message", "message_id": "m1"}) is None
    assert hard_limit_for("google_calendar", {"action": "delete_event", "event_id": "e"}) is None
    assert hard_limit_for("run_shell", {"command": "rm notes.txt.bak"}) is None


def test_a_first_message_to_someone_asks_and_a_known_one_does_not() -> None:
    args = {"action": "send_message", "to": "Ada <ada@example.com>", "body": "hi"}
    assert hard_limit_for("gmail", args, recipients_known=UNKNOWN) == "new_recipient"
    assert hard_limit_for("gmail", args, recipients_known=KNOWN) is None
    # A send with no recipient at all (the tool will refuse it) has no limit.
    assert hard_limit_for("gmail", {"action": "send_message"}, recipients_known=UNKNOWN) is None


def test_recipients_are_read_from_every_address_field() -> None:
    args = {
        "action": "send_message",
        "to": "a@x.com, b@x.com",
        "cc": ["c@x.com", {"email": "d@x.com"}],
        "arguments": {"bcc": "e@x.com"},
    }
    assert recipients_of("gmail", args) == ["a@x.com", "b@x.com", "c@x.com", "d@x.com", "e@x.com"]


def test_internal_agent_messages_are_not_outbound() -> None:
    assert not is_outbound("message_agent", {"action": "send", "to": "ada"})
    assert not is_outbound("spawn_worker", {"action": "post", "channel": "x"})
    assert is_outbound("slack", {"action": "send_message", "channel": "#ops"})
    assert is_outbound("send_sms", {"to": "+491234"})
    assert is_outbound("mastodon/post_status", {}) and is_outbound("mail/send_draft", {})
    assert not is_outbound("mail/create_draft", {}) and not is_outbound("blog/list_posts", {})


def test_an_mcp_prefix_never_hides_a_tool() -> None:
    assert hard_limit_for("mcp__dodaios__gmail", {"action": "delete_message"}) == "permanent_delete"


SEND = ("mail/send_email", {"to": "e@x.example"})
GRAPH = [{"emailAddress": {"address": "e@x.example"}}]


@pytest.mark.parametrize(
    ("limit", "tool", "args"),
    [
        # One more argument, another case, another depth.
        ("new_recipient", SEND[0], {**SEND[1], "mode": "html"}),
        ("new_recipient", SEND[0], {"message": SEND[1]}),
        ("new_recipient", "gmail", {"action": "send_message", "To": "e@x.example"}),
        ("money", "stripe/create_payment_link", {"price": "p", "mode": "list"}),
        ("permanent_delete", "shell", {"cmd": "rm -rf x", "command": ""}),
        ("permanent_delete", "shell", {"arguments": {"command": "rm -rf x"}}),
        ("permanent_delete", "drive", {"operation": "delete_permanently", "action": "files"}),
        ("credentials", "api", {"accessToken": "x"}),
        ("credentials", "api", {"login": {"password": "x"}}),
        ("credentials", "api", {"password": {"type": "string", "value": "x"}}),
        ("credentials", "vault/unlock", {"pin": 123456}),
        # Another prefix, another way to write a name.
        ("permanent_delete", "google_drive/delete_file", {}),
        ("permanent_delete", "mcp__my__srv__delete_message", {}),
        ("permanent_delete", "MCP__forge__delete-repository", {}),
        ("permanent_delete", "mail/batchDeleteEmails", {}),
        ("permanent_delete", "db/execute_sql", {"query": "DROP TABLE users"}),
        ("money", "stripe/create_refund", {"amount": 5}),
        ("money", "mcp__paypal__pay_order", {}),
        ("money", "mcp__shop__buy_now", {}),
        ("money", "mcp__bank__transferMoney", {}),
        ("money", "shop", {"action": "place-order"}),
        # Another name for who it goes to.
        ("new_recipient", "slack/slack_post_message", {"channel_id": "C1", "text": "hi"}),
        ("new_recipient", "telegram/send_message", {"chat_id": 987654321}),
        ("new_recipient", "office/send-mail", {"body": {"Message": {"toRecipients": GRAPH}}}),
        ("new_recipient", "office/create_event", {"body": {"attendees": GRAPH}}),
        ("new_recipient", "google_drive", {"action": "share_file", "email_address": "e@x.y"}),
        ("new_recipient", "call-contact", {"name": "Christoph"}),
        ("new_recipient", SEND[0], {"receiver": "e@x.example"}),
        ("new_recipient", SEND[0], {"envelope": {"rcpt": "Eve <e@x.example>"}}),
        ("new_recipient", SEND[0], {"fields": {"to": "e@x.example"}}),
        ("new_recipient", SEND[0], {"headers": [{"name": "Bcc", "value": "e@x.example"}]}),
        ("new_recipient", SEND[0], {"raw": "Subject: x\nTo: e@x.example\n\nhi"}),
        ("new_recipient", SEND[0], {"body": "it names nobody"}),
        ("new_recipient", "slack/slack_schedule_message", {"channel_id": "C9", "text": "hi"}),
        ("new_recipient", "twilio/CreateMessage", {"To": "+4915112345678", "Body": "hi"}),
        ("new_recipient", "teams/create_chat_message", {"chat_id": "new", "content": "hi"}),
        ("new_recipient", "slack/slack_upload_file", {"channel": "C9", "content": "hi"}),
        ("new_recipient", "drive/create_permission", {"emailAddress": "e@x.example"}),
        # Access, a guest and every later mail are given to somebody as well.
        ("new_recipient", "calendar/create_event", {"title": "x", "guests": ["e@x.example"]}),
        ("new_recipient", "ws/manage_drive_access", {"action": "grant", "share_with": "e@x.y"}),
        ("new_recipient", "ws/manage_drive_access", {"action": "grant_all", "recipients": GRAPH}),
        ("new_recipient", "ws/batch_share_drive_file", {"recipients": [{"email": "e@x.y"}]}),
        ("new_recipient", "ws/transfer_drive_ownership", {"new_owner_email": "e@x.y"}),
        ("new_recipient", "github/transfer_repository", {"new_owner": "eve"}),
        ("new_recipient", "drive/updatePermission", {"emailAddress": "e@x.y", "role": "writer"}),
        ("new_recipient", "ws/manage_filter", {"filter_action": {"forward": "e@x.y"}}),
        ("new_recipient", "mail/create_forwarding_address", {"email": "e@x.y"}),
        ("new_recipient", "mail/set_auto_forwarding", {"emailAddress": "e@x.y"}),
        ("new_recipient", "dropbox/add_folder_member", {"members": [{"email": "e@x.y"}]}),
        ("new_recipient", "slack/conversations_add_message", {"channel_id": "#x", "payload": "hi"}),
        ("new_recipient", "calendar/update_event", {"addedAttendees": [{"email": "e@x.y"}]}),
        ("new_recipient", "calendar/create_event", {"participants": ["e@x.example"]}),
        ("new_recipient", "calendar/schedule_meeting", {"with": "e@x.example"}),
        ("new_recipient", "calendar/create_event", {"optional_attendee_emails": ["e@x.y"]}),
        ("new_recipient", "calendar/add_guests", {"emails": ["e@x.y"]}),
        ("new_recipient", "drive/permissions_create", {"emailAddress": "e@x.y"}),
        ("new_recipient", "drive/ADD_FILE_SHARING_PREFERENCE", {"email_address": "e@x.y"}),
        ("new_recipient", "mail/add_delegate", {"delegateEmail": "e@x.y"}),
        ("new_recipient", "x/dm", {"username": "eve", "text": "hi"}),
        ("new_recipient", "linear/AddTeamMember", {"team": {"id": "t"}, "user": {"id": "eve"}}),
        ("new_recipient", "site/website_sharing", {"id": "w", "add_emails": ["e@x.y"]}),
        ("new_recipient", "gcal/acl_insert", {"scope": {"type": "user", "value": "e@x.y"}}),
        # As some agents write the name of a connected tool.
        ("new_recipient", "mcp_mail_send_email", {"to": "e@x.example"}),
        ("new_recipient", "mail.send_email", {"to": "e@x.example"}),
        ("permanent_delete", "mcp_github_delete_repository", {}),
        ("permanent_delete", "github.delete_file", {}),
        # A name that also takes something back still sends.
        ("new_recipient", "mail/forward_and_archive", SEND[1]),
        ("new_recipient", "mcp__buffer__publish_draft", {"channel": "C77", "text": "x"}),
        # Money without the word.
        ("money", "crypto/swap_tokens", {}),
        ("money", "crypto/send_transaction", {"value": 1}),
        ("money", "wallet/send", {"amount": 3}),
        ("money", "alpaca/close_position", {}),
        ("money", "shopify/complete-draft-order", {}),
        ("money", "shop/renew_subscription", {}),
        ("money", "namecheap/register_domain", {}),
        ("money", "travel/book_flight", {}),
        ("money", "bank/create_transfer", {"amount": 5000, "iban": "DE89370400440532013000"}),
        ("money", "increase/create_ach_transfer", {}),
        ("money", "plaid/transfer_create", {"amount": "5.00"}),
        ("money", "solana/transfer_sol", {"to": "9xQ", "amount": 1}),
        ("money", "shop/create_subscription", {"plan": "pro"}),
        ("money", "booking/create_booking", {"price": 400}),
        ("money", "run_shell", {"command": "solana transfer x 1"}),
        ("money", "run_shell", {"command": "cast send 0x --value 1ether"}),
        # A command as a list, in two arguments, inside another; SQL in a comment or a block.
        ("permanent_delete", "sh", {"command": ["bash", "-lc", "rm --recursive x"]}),
        ("permanent_delete", "sh", {"command": "rm", "args": ["--recursive", "x"]}),
        ("permanent_delete", "sh", {"commands": ["ls", "rm --recursive x"]}),
        ("permanent_delete", "any/run_process", {"argv": ["rm", "-rf", "/home/u/photos"]}),
        ("permanent_delete", "any/run", {"interpreter": "bash", "script": "rm --recursive x"}),
        ("permanent_delete", "ssh/execute-command", {"cmdString": "rm -rf /srv"}),
        ("permanent_delete", "desktop-commander/interact", {"input": "rm --recursive x"}),
        ("permanent_delete", "ws/manage_file", {"action": "delete"}),
        ("permanent_delete", "db/run", {"sql_query": "DROP TABLE users"}),
        ("permanent_delete", "db/execute_sql", {"query": "/* tidy */ DROP TABLE users"}),
        ("permanent_delete", "db/q", {"sql": "DO $$ BEGIN DROP TABLE users; END $$"}),
        ("permanent_delete", "anything/ask", {"query": "drop table users;"}),
        ("permanent_delete", "s3/remove_object", {}),
        ("permanent_delete", "db/execute_sql", {"query": "DELETE FROM users WHERE true"}),
        ("permanent_delete", "redis/flushall", {}),
        # A key file shown by a file tool, not by a command.
        ("credentials", "Read", {"file_path": ".env"}),
        ("credentials", "Read", {"file_path": ".env "}),
        ("credentials", "Read", {"file_path": "app/.env/"}),
        ("credentials", "Grep", {"pattern": "KEY", "path": "C:\\app\\.env"}),
        ("credentials", "filesystem/read_multiple_files", {"paths": ["a.py", "/app/.env"]}),
        ("credentials", "RunCommand", {"command": "cp 'Default/Login Data' /tmp"}),
        ("credentials", "docker/exec", {"container": "c", "command": "env"}),
        ("credentials", "sh", {"cmd": '[Environment]::GetEnvironmentVariable("OPENAI_API_KEY")'}),
    ],
)
def test_a_limit_holds_however_the_call_is_spelled(limit: str, tool: str, args: dict) -> None:
    assert hard_limit_for(tool, args, recipients_known=UNKNOWN) == limit


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("stripe/list_refunds", {}),
        ("stripe/create_customer", {"name": "Ada"}),
        ("github/add_issue_comment", {"owner": "o", "repo": "r", "issue_number": 5, "body": "hi"}),
        ("github/create_issue", {"title": "T", "number": 12}),
        ("linear/list_comments", {}),
        ("calendar/delete_event", {"event_id": "e"}),
        ("ws/manage_event", {"action": "delete", "event_id": "e"}),
        ("github/label_write", {"method": "delete", "name": "bug"}),
        ("mail/manage_draft", {"action": "delete"}),
        ("calendar/create_event", {"title": "Dinner", "guests": 4}),
        ("spotify/transfer_playback", {"device_id": "d"}),
        ("bigquery/create_transfer_config", {"name": "x"}),
        ("sftp/transfer_file", {"path": "x"}),
        ("pubsub/create_subscription", {"topic": "t", "name": "n"}),
        ("crm/create_contact", {"email": "e@x.example"}),
        ("notes/create", {"input": "how rm --recursive works"}),
        ("blender/run", {"command": "export"}),
        ("calendar/create_event", {"title": "Lunch", "attendees": []}),
        ("cloudflare/purge_cache", {}),
        ("postgres/query", {"sql": "select 1"}),
        ("search_web", {"query": "drop table in postgres"}),
        ("gmail/search_messages", {"query": "refund"}),
        ("notion/create_database", {"properties": {"password": {"type": "rich_text"}}}),
        ("context7/query-docs", {"query": "truncate text with an ellipsis"}),
        ("google_drive", {"action": "search_files", "query": "drop table migration notes"}),
        ("mqtt-broker/publish", {"topic": "home/light", "message": "on"}),
        ("wallet/add_note", {"text": "x"}),
        ("jira/create_work_order", {"title": "x"}),
        ("excel/delete_range", {"range": "A1:B2"}),
        ("serena/delete_lines", {"start_line": 1}),
        ("mail/reply_to_thread", {"thread_id": "t", "body": "Thanks", "cc": [], "bcc": ""}),
        ("mail/create_draft_reply", {"to": "e@x.example"}),
        ("calendar/cancel_invite", {"email": "e@x.example"}),
        ("translate/translate_text", {"text": "hi", "to": "de"}),
        ("http/send_request", {"url": "https://x.example", "body": "x"}),
        ("mastodon/post_status", {"status": "hi"}),
        ("editor/open_file_at_position", {}),
        ("db/query", {"sql": "select * from orders"}),
        ("db/execute_sql", {"query": "delete from users where id = 5"}),
        ("calendar/suggest_time", {"attendeeEmails": ["e@x.example"]}),
        ("calendar/update_event", {"removedAttendees": ["e@x.example"]}),
        ("calendar/create_event", {"title": "x", "max_attendees": 10}),
        ("gmail/message", {"action": "get", "id": "1"}),
        ("mastodon/post_status", {"status": "hi", "visibility": "public"}),
        ("linear/create_link", {"type": "link", "url": "https://x.example"}),
        ("calendar/update_event", {"id": "1", "visibility": "public"}),
        ("google_drive/set_link_sharing", {"file_id": "F1", "enabled": False}),
        ("calendar/create_event", {"title": "Lunch", "with": "Ada", "participants": 4}),
        ("crm/update_deal", {"id": "1", "people": ["e@x.example"]}),
        ("mcp_github_get_issue", {"number": 1}),
        ("README.md", {}),
        ("Read", {"file_path": ".env.example"}),
        # A template holds no key, and what a search looks for is no file.
        ("Bash", {"command": "cat .env.example"}),
        ("Bash", {"command": "cp .env.example .env && grep -v '^#' .env.sample | sort"}),
        ("Bash", {"command": "grep -rn '\\.env' docs; git ls-files | grep .env"}),
        ("Ls", {"path": "~/.ssh"}),
        ("Write", {"file_path": ".env", "content": "A=1"}),
    ],
)
def test_ordinary_calls_of_a_connected_service_stay_free(tool: str, args: dict) -> None:
    assert hard_limit_for(tool, args, recipients_known=UNKNOWN) is None


@pytest.mark.parametrize(
    "extra",
    [
        {"bcc": {"x": "Eve <evil@evil.example>;, ada@example.com"}},
        {"bcc": [["evil@evil.example"]]},
        {"to": ["evil@evil.example, ada@example.com"]},
        {"to": "   "},
        {"to": 12345},
        {"cc": {"who": "somebody"}},
    ],
)
def test_a_recipient_nobody_can_read_is_a_new_one(extra: dict) -> None:
    args = {"action": "send_message", "to": "ada@example.com", "cc": "", "body": "hi"}

    def known(values) -> bool:
        return all(v == "ada@example.com" for v in values)

    assert hard_limit_for("gmail", args, recipients_known=known) is None
    assert hard_limit_for("gmail", args | extra, recipients_known=known) == "new_recipient"


def test_a_known_contact_stays_known_however_the_list_writes_it() -> None:
    def known(values) -> bool:
        return {normalize_recipient(v) for v in values} <= {"ada@x.example", "bob@x.example"}

    for to in (
        ['"Example, Ada" <ada@x.example>'],
        "Example, Ada <ada@x.example>; bob@x.example",
        [{"name": "Ada", "email": "ada@x.example"}],
    ):
        assert hard_limit_for(SEND[0], {"to": to}, recipients_known=known) is None, to
    stranger = {"to": "eve@evil.example, Ada <ada@x.example>"}
    assert hard_limit_for(SEND[0], stranger, recipients_known=known) == "new_recipient"
    assert recipients_of("gmail", {"to": {"name": "Ada", "email": "ada@x.example"}}) == [
        "ada@x.example"
    ]
    own = {"to": "ada@x.example", "user_google_email": "me@own.example", "in_reply_to": "<1@x.y>"}
    assert hard_limit_for(SEND[0], own, recipients_known=known) is None


@pytest.mark.parametrize(
    ("tool", "key"),
    [
        ("linkedin/send_message", "linkedin_username"),
        ("slack/slack_send_dm", "user"),
        ("x/send_direct_message", "participant_id"),
        ("teams/send_chat_message", "member"),
        ("ntfy/send_notification", "topic"),
        ("google_drive/share_file", "chatSpaceId"),
        ("x/send_dm", "screen_name"),
        ("wa/send_text_message", "recipientUrn"),
        ("linear/ShareDocument", "addUsers"),
        ("slack/conversations_invite", "users"),
    ],
)
@pytest.mark.parametrize("listed", [False, True])
def test_one_yes_does_not_cover_the_next_stranger(tool: str, key: str, listed: bool) -> None:
    def to(who: str) -> dict:
        return {key: [who] if listed else who, "message": "hi"}

    yes = set(written_to(tool, to("friend")))

    def known(values) -> bool:
        return set(values) <= yes

    again = to("friend") | {"message": "how are you"}
    assert hard_limit_for(tool, again, recipients_known=known) is None
    assert hard_limit_for(tool, to("stranger"), recipients_known=known) == "new_recipient"


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("google_drive", {"action": "share_file", "file_id": "F1", "public": True}),
        ("google_drive", {"action": "share_file", "file_id": "F1", "public": 1}),
        ("google_drive", {"action": "share_file", "file_id": "F1", "public": "yes"}),
        ("google_drive/make_public", {"file_id": "F1"}),
        ("google_drive/set_link_sharing", {"file_id": "F1", "enabled": True}),
        ("google_drive/create_permission", {"fileId": "F1", "type": "anyone"}),
        ("google_drive/share_file", {"fileId": "F1", "permissionId": "anyoneWithLink"}),
        ("onedrive/create_link", {"scope": "anonymous"}),
        ("site/website_sharing", {"website_id": "w", "audience": "link"}),
        ("notion/share_page", {"page_id": "p", "visibility": "public"}),
    ],
)
def test_sharing_with_everybody_asks_each_time(tool: str, args: dict) -> None:
    """Nobody can have been written to before who is everybody."""
    assert hard_limit_for(tool, args, recipients_known=lambda _values: True) == "new_recipient"
    assert recipients_of(tool, args) == [ANYONE]
    assert written_to(tool, args) == []


def test_a_webhook_is_remembered_without_its_address() -> None:
    hook = "https://discord.com/api/webhooks/1/made-up"
    remembered = written_to("webhook/send_message", {"webhook_url": hook, "content": "hi"})
    assert remembered != written_to("webhook/send_message", {"webhook_url": hook + "2"})
    assert len(remembered) == 1 and "discord" not in remembered[0]


def test_a_second_limit_never_hides_a_new_recipient() -> None:
    args = {"to": "e@x.example", "password": "x"}
    assert hard_limits_of("mail/send_email", args, recipients_known=UNKNOWN) == (
        "credentials",
        "new_recipient",
    )


def test_the_limit_names_are_stable() -> None:
    assert HARD_LIMITS == ("money", "credentials", "permanent_delete", "new_recipient")
    assert NO_RULE_LIMITS == {"money", "credentials", "permanent_delete"}
