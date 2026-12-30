"""Approvals: rule matching, the verdict order, queue → resolve, expiry parks."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from dodaios.society.approvals import Approvals, Verdict, decide, matches, must_ask
from dodaios.society.events import ApprovalState, MsgType
from dodaios.society.roster import Roster
from dodaios.society.store import SocietyStore


@pytest.fixture
async def world(tmp_path: Path):
    store = SocietyStore(tmp_path / "society.db")
    await store.open()
    roster = Roster(store)
    try:
        yield store, roster, Approvals(store, ttl_ms=1000)
    finally:
        await store.close()


def test_pattern_matching():
    assert matches("plugin:gmail", "plugin:gmail")
    assert matches("plugin:gmail:send", "plugin:gmail", "send")
    assert not matches("plugin:gmail:send", "plugin:gmail", "read")
    assert matches("plugin:gmail:*", "plugin:gmail", "anything")
    assert matches("plugin:*", "plugin:gmail")
    assert not matches("plugin:*", "cli:gh")
    assert not matches("", "plugin:gmail")


async def test_verdict_order(world):
    """A pre-migration row (``approval_mode`` NULL) keeps the legacy
    rules → always-allow → ceiling order."""
    _, roster, _ = world
    created, _ = await roster.create(
        name="Mailbox",
        permission_ceiling="monitor",
        approval_rules={"require_approval": ["plugin:gmail:send"], "always_allow": ["cli:gh"]},
    )
    agent = replace(created, approval_mode=None)
    assert decide(agent, "plugin:gmail", "monitor", verb="read") is Verdict.RUN
    assert decide(agent, "plugin:gmail", "monitor", verb="send") is Verdict.QUEUE
    assert decide(agent, "cli:gh", "monitor") is Verdict.RUN
    assert decide(agent, "cli:gh", "ask") is Verdict.RUN  # always_allow = a standing yes up to ask
    assert decide(agent, "cli:gh", "block") is Verdict.BLOCK
    assert decide(agent, "core:search-web", "safe") is Verdict.RUN
    assert decide(agent, "core:run-shell", "ask") is Verdict.QUEUE
    assert decide(agent, "plugin:spotify", "block") is Verdict.BLOCK

    strict, _ = await roster.create(name="Reader", permission_ceiling="safe")
    strict = replace(strict, approval_mode=None)
    assert decide(strict, "core:search-web", "safe") is Verdict.RUN
    assert decide(strict, "plugin:gmail", "monitor") is Verdict.QUEUE

    trusting, _ = await roster.create(name="Doer", permission_ceiling="ask")
    trusting = replace(trusting, approval_mode=None)
    assert decide(trusting, "plugin:gmail", "monitor") is Verdict.RUN
    assert decide(trusting, "plugin:gmail", "ask") is Verdict.QUEUE  # ask still asks a human


async def test_verdict_order_per_approval_mode(world):
    """Explicit modes: blocks win in every mode; Bypass runs up to the ceiling,
    denies above it and queues nothing; Ask queues what a require-approval rule
    names and everything past a safe read; Always ask queues everything, even a
    standing yes."""
    _, roster, _ = world
    rules = {"require_approval": ["plugin:gmail:send"], "always_allow": ["cli:gh"]}

    bypass, _ = await roster.create(name="Bypasser", approval_rules=rules)
    assert str(bypass.approval_mode) == "bypass"  # the new-agent default
    assert str(bypass.permission_ceiling) == "ask"
    assert decide(bypass, "core:search-web", "safe") is Verdict.RUN
    assert decide(bypass, "plugin:gmail", "monitor", verb="read") is Verdict.RUN
    assert decide(bypass, "core:run-shell", "ask") is Verdict.RUN
    assert decide(bypass, "plugin:gmail", "monitor", verb="send") is Verdict.RUN
    assert decide(bypass, "plugin:gmail", "ask", verb="send") is Verdict.RUN
    assert decide(bypass, "plugin:spotify", "block") is Verdict.BLOCK
    assert decide(bypass, "cli:gh", "block") is Verdict.BLOCK

    capped, _ = await roster.create(
        name="Capped", permission_ceiling="monitor", approval_rules=rules
    )
    assert str(capped.approval_mode) == "bypass"
    assert decide(capped, "plugin:gmail", "monitor", verb="read") is Verdict.RUN
    # Bypass removes prompts, not the ceiling: above it the call is denied.
    assert decide(capped, "core:run-shell", "ask") is Verdict.BLOCK
    assert decide(capped, "cli:gh", "ask") is Verdict.RUN  # the person's standing yes
    assert decide(capped, "plugin:gmail", "ask", verb="send") is Verdict.BLOCK

    asker, _ = await roster.create(name="Asker", approval_mode="ask", approval_rules=rules)
    assert decide(asker, "core:search-web", "safe") is Verdict.RUN
    assert decide(asker, "plugin:gmail", "monitor", verb="read") is Verdict.QUEUE
    assert decide(asker, "core:run-shell", "ask") is Verdict.QUEUE
    assert decide(asker, "cli:gh", "ask") is Verdict.RUN  # standing yes up to ask
    assert decide(asker, "plugin:gmail", "safe", verb="send") is Verdict.QUEUE
    assert decide(asker, "plugin:spotify", "block") is Verdict.BLOCK

    always, _ = await roster.create(
        name="Careful", approval_mode="always_ask", approval_rules=rules
    )
    assert decide(always, "core:search-web", "safe") is Verdict.QUEUE
    assert decide(always, "cli:gh", "monitor") is Verdict.QUEUE  # ignores the standing yes
    assert decide(always, "plugin:spotify", "block") is Verdict.BLOCK


async def test_enqueue_resolve_and_board_projection(world):
    store, roster, approvals = world
    await roster.create(name="Mailbox")
    item = await approvals.enqueue(
        agent_id="mailbox",
        trace_id="t",
        capability="plugin:gmail",
        action={"verb": "send", "to": "boss@example.com"},
        summary="Send the weekly report",
    )
    assert item.state is ApprovalState.PENDING
    assert [a.id for a in await approvals.pending()] == [item.id]
    board = await store.events_for_trace("t")
    assert [e.msg_type for e in board] == [MsgType.HOLD]
    assert board[0].payload["approval_id"] == item.id

    done = await approvals.resolve(item.id, approve=True, note="ok")
    assert done.state is ApprovalState.APPROVED and done.note == "ok"
    board = await store.events_for_trace("t")
    assert [e.msg_type for e in board] == [MsgType.HOLD, MsgType.RELEASE]
    assert await approvals.pending() == []
    # Resolving twice is a no-op.
    assert (await approvals.resolve(item.id, approve=False)).state is ApprovalState.APPROVED

    denied = await approvals.enqueue(
        agent_id="mailbox", trace_id="u", capability="plugin:gmail", action={}, summary="x"
    )
    out = await approvals.resolve(denied.id, approve=False)
    assert out.state is ApprovalState.DENIED
    veto = (await store.events_for_trace("u"))[-1]
    assert veto.msg_type is MsgType.VETO and veto.payload["reason"] == "blocked_by_policy"
    with pytest.raises(KeyError):
        await approvals.resolve("nope", approve=True)


async def test_inline_browser_approval_does_not_queue_a_second_chat_turn(world):
    store, roster, approvals = world
    await roster.create(name="Browser")
    item = await approvals.enqueue(
        agent_id="browser", trace_id="inline", capability="core:browser",
        action={"action": {"input": {"text": "test"}}, "resume_in_place": True},
        summary="Type in the disposable form",
    )
    await approvals.resolve(item.id, approve=True)
    event = (await store.events_for_trace("inline"))[-1]
    assert event.msg_type is MsgType.RELEASE
    assert event.to_agent == "user"
    assert event.payload["agent_id"] == "browser"
    assert await store.pending_deliveries() == []


async def test_expiry_parks_and_resurfaces(world, monkeypatch):
    _, roster, approvals = world
    await roster.create(name="Mailbox")
    item = await approvals.enqueue(
        agent_id="mailbox", trace_id="t", capability="plugin:gmail", action={}, summary="x"
    )
    assert await approvals.expire_due(now=item.expires_ms - 1) == 0
    assert await approvals.expire_due(now=item.expires_ms) == 1
    parked = await approvals.get(item.id)
    assert parked is not None and parked.state is ApprovalState.BLOCKED
    # Still on the person's list — never dropped.
    assert [a.id for a in await approvals.pending()] == [item.id]
    # Expiry above uses a simulated future; resurfacing must use that same clock.
    monkeypatch.setattr("dodaios.society.approvals.now_ms", lambda: item.expires_ms + 2)
    revived = await approvals.resurface()
    assert [a.state for a in revived] == [ApprovalState.PENDING]
    assert revived[0].expires_ms > item.expires_ms


@pytest.mark.parametrize("approve", [True, False])
@pytest.mark.parametrize("expired", [False, True])
async def test_the_queue_keeps_a_call_only_until_it_is_answered(tmp_path, approve, expired):
    """Over a restart and past its expiry a yes still runs the exact call; then nothing of the
    call is left in the file."""
    body = "A private diagnosis. " * 500  # longer than a page of the file
    call = {"name": "gmail", "args": {"to": "anna@example.org", "body": body}}
    path = tmp_path / "society.db"
    store = SocietyStore(path)
    await store.open()
    await Roster(store).create(name="Mailbox")
    queue = Approvals(store, ttl_ms=0 if expired else 60_000)
    item = await queue.enqueue(
        agent_id="mailbox", trace_id="t", capability="plugin:gmail",
        action={"tool": "gmail", "what": "a mail"}, summary="a mail", call=call,
    )
    assert await queue.expire_due() == expired
    await store.close()
    assert b"private diagnosis" in path.read_bytes()

    store = SocietyStore(path)
    await store.open()
    answered = []
    queue = Approvals(store, on_parked_answer=answered.append)
    try:
        [waits] = await queue.pending()
        assert waits.action["call"] == call
        await queue.resolve(item.id, approve=approve)
        assert [row.action["call"] for row in answered] == [call]
        kept = await queue.get(item.id)
        assert kept is not None and kept.action == {"tool": "gmail", "what": "a mail"}
        await queue.resolve(item.id, approve=approve)
        assert len(answered) == 1
    finally:
        await store.close()
    assert b"private diagnosis" not in path.read_bytes()


async def test_an_always_allow_pattern_runs_an_ask_tier_call(world):
    """The card's "Always allow" is the person's standing yes: it lifts an
    ask-tier call; a blocked class stays blocked."""
    _, roster, _ = world
    rules = {"require_approval": [], "always_allow": ["plugin:gmail:send"]}
    for mode in (None, "ask"):
        created, _ = await roster.create(
            name=f"Mailbox {mode}", permission_ceiling="ask", approval_rules=rules
        )
        agent = replace(created, approval_mode=mode)
        assert decide(agent, "plugin:gmail", "ask", verb="send") is Verdict.RUN
        assert decide(agent, "plugin:gmail", "monitor", verb="send") is Verdict.RUN
        assert decide(agent, "plugin:gmail", "block", verb="send") is Verdict.BLOCK
        assert decide(agent, "plugin:gmail", "ask", verb="read") is Verdict.QUEUE


_CALENDAR = [f"plugin:google_calendar:{verb}" for verb in ("create", "update", "delete")]
_REVIEWER = ["cli:gh:merge", "cli:gh:close"]


@pytest.mark.parametrize(
    ("rules", "capability", "args"),
    [
        (["plugin:gmail:send"], "plugin:gmail", {"action": "send_message", "to": "a@b.example"}),
        (["plugin:gmail:Send"], "plugin:gmail", {"operation": "sendMessage"}),
        (_CALENDAR, "plugin:google_calendar", {"action": "delete_event"}),
        # An argument the tool does not use hides nothing.
        (["plugin:clip:delete"], "plugin:clip", {"action": "list", "operation": "delete"}),
        # The command line of the same service.
        (["plugin:gmail:send"], "cli:gws", {"command": "gws gmail users messages send --json x"}),
        (["plugin:gmail:send"], "cli:gws", {"command": "gws gmail +reply --body 'hi there'"}),
        (["plugin:gmail"], "cli:gws", {"command": "gws gmail users messages list"}),
        (_CALENDAR, "cli:gws", {"command": "gws calendar events patch --json x"}),
        (_REVIEWER, "cli:gh", {"command": "gh -R o/r pr merge 12 --squash"}),
        (_REVIEWER, "cli:gh", {"command": "gh api -X PUT repos/o/r/pulls/12/merge"}),
        (_REVIEWER, "cli:gh", {"command": "gh api -X PUT '/repos/o/r/pulls/12/merge?a=b'"}),
        (_REVIEWER, "cli:gh", {"command": "gh api --method POST /repos/o/r/merges -f base=main"}),
        # An option before the verb takes a word, so a reading verb there proves nothing.
        (_REVIEWER, "cli:gh", {"command": "gh --body issue -t list pr merge 12"}),
        (["cli:gh:create"], "plugin:github", {"action": "create_issue"}),
        (["cli:gh:create"], "cli:gh", {"command": "gh issue new --title x"}),
        (_REVIEWER, "cli:gh", {"command": "gh api graphql -f query='mutation{closeIssue}'"}),
        (_REVIEWER, "cli:gh", {"command": "gh api /graphql -f query='mutation{closeIssue}'"}),
        (["plugin:vercel:deploy"], "cli:vercel", {"command": "vercel --prod"}),
        (_REVIEWER, "mcp:github/merge_pull_request", {"number": 12}),
        (["mcp:github"], "mcp:github/list_issues", {}),
        (["cli:aws:delete"], "cli:aws", {"command": "aws lambda delete-function --name x"}),
        (["plugin:gmail:send"], "cli:gws", {"command": "gws gmail +reply-all --body hi"}),
        # A raw request: the field in any spelling, and a content the line does not show.
        *(
            (["cli:gh:close"], "cli:gh", {"command": f"gh api -X PATCH repos/o/r/pulls/1 {field}"})
            for field in ("--raw-field=state=closed", "-fstate=closed", "--input x.json")
        ),
        # ``vercel`` alone deploys, whatever options, team or folder stand next to it.
        *(
            (["plugin:vercel:deploy"], "cli:vercel", {"command": f"vercel {rest}"})
            for rest in ("--prod --scope my-team", "site --prod", "--cwd env --prod", "-t abc")
        ),
        # The agent's own shell runs the same command lines.
        (_REVIEWER, "plugin:society_shell", {"command": "cd repo && gh pr merge 12"}),
        (_REVIEWER, "plugin:society_shell", {"command": "bash -lc 'GH_TOKEN=x gh issue close 5'"}),
    ],
)
def test_an_ask_first_rule_covers_what_the_call_does(rules, capability, args):
    assert must_ask(rules, capability, args)


_MERGE_OR_DEPLOY = ["cli:gh:merge", "plugin:vercel:deploy"]


@pytest.mark.parametrize(
    "line",
    [
        "if gh pr merge 12; then echo ok; fi",
        "{ gh pr merge 12; }",
        "! gh pr merge 12",
        'eval "gh pr merge 12"',
        "for n in 1 2; do gh pr merge $n; done",
        "gh pr \\\n merge 12",
        "gh 2>&1 pr merge 12",
        'g"h" pr \\merge 12',
        r'"C:\Program Files\GitHub CLI\gh.exe" pr merge 12',
        'echo "$(gh pr merge 12)"',
        "echo gh pr merge 12 | sh",
        "echo gh pr merge 12 | sudo bash -s",
        "bash <<EOF\ngh pr merge 12\nEOF",
        """awk 'BEGIN { system("gh pr merge 12") }'""",
        "alias m='gh pr merge'; m 12",
        # No list of wrappers: one nobody has thought of runs the program as well.
        "sudo -u git gh pr merge 12",
        "find . -name x -exec gh pr merge {} \\;",
        "anything run gh pr merge 12",
        "ssh host 'cd repo && gh pr merge 12'",
        "npx vercel",
        "npx -y vercel@latest --prod",
        "pnpm dlx vercel --prod",
        "bunx vercel deploy",
        "anything run -- vercel",
        "anything run -- npx vercel deploy",
        "anything run -- npm exec vercel",
        "vercel \\\n --prod",
        "vc --prod",
        "npx vc --yes",
        "deno run -A npm:vercel --prod",
        "ssh host vercel deploy",
        "ssh host vercel",
        "docker compose exec web vercel",
        "docker exec -u node web vercel deploy",
        # Program code writes the words of a command as a list.
        """python3 -c "import subprocess; subprocess.run(['gh', 'pr', 'merge', '12'])" """,
        """python3 -c "import os; os.system(f'gh pr merge {n}')" """,
        """node -e "require('child_process').spawnSync('gh',['pr','merge','12'],{cwd:'x'})" """,
        "ruby -e 'system(*%w[gh pr merge 12])'",
        "python3 <<'PY'\nrun([\n  'gh',\n  'pr', 'merge', '12',\n])\nPY",
        """ruby -e 'system "gh", "pr", "merge", "12"' """,
        """deno eval "new Deno.Command('gh', {args: ['pr','merge','12']}).spawn()" """,
        'Start-Process gh -ArgumentList "pr","merge","12"',
        'Start-Process vercel -ArgumentList "deploy","--prod"',
        "gh pr merge 12 --body --help",
        # What a here-document wrote is run in the same line.
        "cat > d.sh <<'EOF'\nvercel --prod\nEOF\nchmod +x d.sh && ./d.sh",
        "tee /tmp/d.sh <<'EOF'\nvercel --prod\nEOF\n. /tmp/d.sh",
        "cat <<EOF | tee d.sh | ssh host\nvercel --prod\nEOF",
        "$(cat <<'EOF'\ngh pr merge 12\nEOF\n)",
        "bash -c \"$(cat <<'EOF'\ngh pr merge 12\nEOF\n)\"",
        "x=$(cat <<'EOF'\ngh pr merge 12\nEOF\n)\neval \"$x\"",
        "sh <(cat <<'EOF'\ngh pr merge 12\nEOF\n)",
        "sh -c \"`cat <<'EOF'\ngh pr merge 12\nEOF\n`\"",
        "cat > notes.md <<EOF\n$(gh pr merge 12)\nEOF",
        *(
            f"cat > x.md <<'EOF'\ngh pr merge 12\nEOF\n{run}"
            for run in ("bash x.md", ". ./x.md", "ssh host < x.md", "chmod +x x.md && ./x.md")
        ),
        "gh pr merge 12 --subject pytest",
    ],
)
def test_a_shell_line_is_read_however_it_starts_the_program(line):
    assert must_ask(_MERGE_OR_DEPLOY, "plugin:society_shell", {"command": line})


@pytest.mark.parametrize(
    "line",
    [
        "git commit -m 'gh pr merge asks now, use `gh pr merge` less'",
        "if ! grep -q 'gh pr merge' notes; then ls; fi",
        "cat > notes.md <<'EOF'\nDon't use gh to merge, we deploy with vercel --prod.\nEOF",
        "cat > plan.md <<'EOF'\n- gh pr merge 12\n2. vercel --prod\nEOF",
        'gh pr comment 12 --body "gh pr merge failed"',
        "gh pr checkout fix-merge",
        "npm install --save-dev vercel && cd vercel && npm run build",
        "command -v vercel",
        "vercel --scope my-team env ls",
        "npx vercel logs x",
        "tar czf site.tgz vercel",
        "gcc -o vc main.c && ./vc",
        "docker exec web cat vercel",
        "docker build -t vercel -f Dockerfile .",
        """python3 -c "import subprocess; subprocess.run(['gh', 'pr', 'list'])" """,
        """python3 -c "names = ['github', 'vercel']; print(names)" """,
        "cat > notes.md <<'EOF'\n[gh pr merge 12, vercel --prod]\nEOF",
        # A text that ends in a file or a message, also with the command on a line of its own.
        "cat > README.md <<'EOF'\n```bash\nvercel --prod\n```\nEOF\nnpm test",
        "cat > d.sh <<'EOF'\nvercel --prod\nEOF\nchmod +x d.sh && git add d.sh",
        "git commit -F - <<'EOF'\nMore docs\n\ngh pr merge 12\nEOF",
        "gh pr create --body \"$(cat <<'EOF'\nvercel --prod\nEOF\n)\"",
        "text=$(cat <<'EOF'\nvercel --prod\nEOF\n)\ngh pr comment 12 --body \"$text\"",
        "cat <<'EOF' | gh pr comment 12 --body-file -\ngh pr merge 12\nEOF",
        "cat > docs/x.md <<'EOF'\nvercel --prod\nEOF\nnpx prettier --write docs/x.md",
        "pytest -k 'vercel or gh'",
        "python3 -m pytest tests -k 'gh and merge'",
        "gh pr merge --help 2>&1 | head -40",
        "gh help pr merge",
        "vercel help deploy",
        "npm run build -- vercel",
    ],
)
def test_a_shell_line_that_only_names_the_program_runs(line):
    assert not must_ask(_MERGE_OR_DEPLOY, "plugin:society_shell", {"command": line})


def test_a_long_shell_line_is_read_in_linear_time():
    """The tier check runs on the event loop; it once took minutes for such a line."""
    import time

    started = time.process_time()
    for filler in (
        "a=" * 40_000, "'$( " * 20_000, "\n" * 80_000, 'gh "' + "x " * 40_000,
        "['gh', " * 15_000, "-- " * 30_000 + "vercel", "," + " " * 80_000,
    ):
        must_ask(_MERGE_OR_DEPLOY, "plugin:society_shell", {"command": f"gh <<A {filler}"})
    assert time.process_time() - started < 10


@pytest.mark.parametrize(
    ("rules", "capability", "args"),
    [
        (["plugin:gmail:send"], "plugin:gmail", {"action": "create_draft"}),
        (["plugin:gmail:send"], "cli:gws", {"command": "gws gmail users messages modify --json x"}),
        (["plugin:gmail"], "cli:gws", {"command": "gws drive files list"}),
        (_CALENDAR, "plugin:google_calendar", {"action": "list_events"}),
        (_CALENDAR, "cli:gws", {"command": "gws gmail users drafts create --json x"}),
        (_REVIEWER, "cli:gh", {"command": "gh pr list --state closed"}),
        (_REVIEWER, "cli:gh", {"command": "gh issue list -R o/r --label close"}),
        (_REVIEWER, "cli:gh", {"command": "gh search prs --merged close"}),
        (["cli:gh:create"], "cli:gh", {"command": "gh issue list --label new"}),
        (_REVIEWER, "cli:gh", {"command": "gh pr edit 12 --add-label close"}),
        (["cli:gh:create"], "plugin:github", {"action": "add_label"}),
        (["cli:gh:create"], "plugin:github", {"action": "add_issue_comment"}),
        (_REVIEWER, "cli:gh", {"command": "gh pr view 12 --json mergeable,mergedAt"}),
        (_REVIEWER, "cli:gh", {"command": "gh pr comment 12 --body 'merge after the close'"}),
        (_REVIEWER, "cli:gh", {"command": "gh api repos/o/r/pulls/12/comments -f body=hi"}),
        (["plugin:vercel:deploy"], "cli:vercel", {"command": "vercel --version"}),
        (_REVIEWER, "mcp:github/list_pull_requests", {}),
        (_REVIEWER, "plugin:society_shell", {"command": "git merge main && ls projects/gh"}),
        (_REVIEWER, "plugin:society_shell", {"command": "grep -rn 'gh pr merge' docs"}),
    ],
)
def test_an_ask_first_rule_leaves_other_calls_alone(rules, capability, args):
    assert not must_ask(rules, capability, args)


async def test_a_standing_yes_is_read_to_the_letter(world):
    """``always_allow`` never grows: another action of the same tool still asks."""
    _, roster, _ = world
    agent, _ = await roster.create(
        name="Mailbox", approval_mode="ask",
        approval_rules={"require_approval": [], "always_allow": ["plugin:gmail:send"]},
    )
    assert decide(agent, "plugin:gmail", "ask", verb="send_message") is Verdict.QUEUE
