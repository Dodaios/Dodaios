"""Seed an isolated data root with synthetic chats, coding threads and projects.

    python scripts/bench/seed_desktop_profile.py <root> [--threads 460] [--lead-turns 150]

For ``scripts/bench/desktop_start.cjs --profile <root>``. An empty profile hides
what a start costs a person who uses the app: the sidebar asks about every
coding thread, the home conversation is long, and both grow with use.

Writes ``<root>/projects/<name>/`` (git repositories with files and a few
uncommitted changes), ``<root>/data/agent_chat.db`` (coding threads of mixed
length whose folder is one of the projects, and one long assistant
conversation) and ``<root>/seed.json`` (what was made). The same random seed
gives the same profile. No provider is contacted and nothing outside ``<root>``
is written; never point it at a real data folder.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import time
from pathlib import Path

from dodaios.agent_chat.store import AgentChatStore

R = random.Random(20261215)  # noqa: S311 - benchmark filler text, nothing secret


def _hex(length: int) -> str:
    """An id drawn from the seeded generator, so the same seed gives the same profile."""
    return f"{R.getrandbits(length * 4):0{length}x}"


WORDS = (
    "refactor startup path cache thread list render boundary websocket replay snapshot "
    "scroll anchor composer draft provider model session turn tool result diff patch "
    "worktree branch merge queue gate budget chunk bundle lazy prefetch hydrate store "
    "selector memo effect layout paint frame idle stream token buffer index query"
).split()


def sentence(n: int) -> str:
    return " ".join(R.choice(WORDS) for _ in range(n)).capitalize() + "."


def markdown_answer(big: bool) -> str:
    parts = [f"## {sentence(4)}", "", sentence(22), ""]
    for _ in range(3 if big else 1):
        parts += [f"- **{R.choice(WORDS)}**: {sentence(10)}" for _ in range(4)]
        parts += [
            "",
            "```ts",
            *[
                f"export function {R.choice(WORDS)}{i}(input: string): number {{\n"
                f"  const value = input.length * {i};\n  return value + {R.randint(1, 99)};\n}}"
                for i in range(6 if big else 2)
            ],
            "```",
            "",
            sentence(30),
            "",
        ]
    if big:
        parts += ["| File | Change | Lines |", "|---|---|---|"]
        parts += [
            f"| `src/{R.choice(WORDS)}/{R.choice(WORDS)}.ts` | {sentence(5)} "
            f"| {R.randint(1, 400)} |"
            for _ in range(8)
        ]
    return "\n".join(parts)


def make_project(root: Path, name: str, files: int) -> Path:
    path = root / "projects" / name
    if (path / ".git").exists():
        return path
    path.mkdir(parents=True, exist_ok=True)
    dirs = [
        "src",
        "src/components",
        "src/lib",
        "src/store",
        "src/views",
        "tests",
        "docs",
        "scripts",
        "src/components/agentic",
        "src/components/layout",
    ]
    for i in range(files):
        d = path / dirs[i % len(dirs)] / (f"sub{i % 7}" if i % 3 == 0 else "")
        d.mkdir(parents=True, exist_ok=True)
        ext = ["ts", "tsx", "py", "md", "json", "css"][i % 6]
        body = "\n".join(f"// line {n}: {sentence(8)}" for n in range(40 + (i % 5) * 60))
        (d / f"{R.choice(WORDS)}_{i}.{ext}").write_text(body, encoding="utf-8")
    env = {
        "GIT_AUTHOR_NAME": "seed",
        "GIT_AUTHOR_EMAIL": "seed@example.invalid",
        "GIT_COMMITTER_NAME": "seed",
        "GIT_COMMITTER_EMAIL": "seed@example.invalid",
        "HOME": str(root / "home"),
        "PATH": os.environ.get("PATH", ""),
    }
    for cmd in (
        ["git", "init", "-q", "-b", "main"],
        ["git", "add", "-A"],
        ["git", "commit", "-q", "-m", "seed"],
    ):
        subprocess.run(
            cmd, cwd=path, env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
    # a few uncommitted changes so the Changes tab has content
    for i, f in enumerate(sorted(path.glob("src/lib/*.ts"))[:6]):
        f.write_text(f.read_text(encoding="utf-8") + f"\n// changed {i}\n", encoding="utf-8")
    return path


def add_turn(
    store: AgentChatStore,
    sid: str,
    ts: int,
    *,
    tools: int,
    big: bool,
    subagents: int = 0,
    provider: str = "claude-api",
    model: str = "claude-fable-5-2",
) -> tuple[int, int]:
    """One person message and the agent's answer. Returns (new ts, events written)."""
    n = 0
    turn = _hex(12)

    def put(kind: str, payload: dict) -> None:
        nonlocal ts, n
        ts += R.randint(200, 4000)
        store.append_event(sid, {"kind": kind, "payload": payload, "ts_ms": ts})
        n += 1

    put("user_message", {"text": sentence(R.randint(8, 40))})
    put(
        "turn_started",
        {
            "turn_id": turn,
            "provider": provider,
            "model": model,
            "effort": "high",
            "runner": "claude-cli",
        },
    )
    put("reasoning", {"turn_id": turn, "text": sentence(40), "duration_ms": R.randint(500, 9000)})
    for _ in range(subagents):
        aid = f"toolu_{_hex(16)}"
        put(
            "subagent_started",
            {
                "turn_id": turn,
                "agent_id": aid,
                "description": sentence(5),
                "agent_type": "general-purpose",
                "prompt": sentence(60),
                "background": False,
            },
        )
        for _ in range(4):
            cid = f"toolu_{_hex(16)}"
            put(
                "tool_call",
                {
                    "turn_id": turn,
                    "agent_id": aid,
                    "call_id": cid,
                    "name": "Grep",
                    "input": {"pattern": R.choice(WORDS), "path": "src"},
                },
            )
            put(
                "tool_result",
                {
                    "turn_id": turn,
                    "agent_id": aid,
                    "call_id": cid,
                    "output": "\n".join(
                        f"src/{R.choice(WORDS)}.ts:{R.randint(1, 900)}: {sentence(6)}"
                        for _ in range(12)
                    ),
                    "is_error": False,
                    "duration_ms": R.randint(20, 800),
                },
            )
        put(
            "assistant_text",
            {
                "turn_id": turn,
                "agent_id": aid,
                "message_id": _hex(12),
                "text": markdown_answer(False),
            },
        )
        put(
            "subagent_finished",
            {
                "turn_id": turn,
                "agent_id": aid,
                "status": "done",
                "summary": sentence(20),
                "tokens": R.randint(2000, 90000),
                "tool_uses": 4,
                "duration_ms": R.randint(4000, 90000),
            },
        )
    for t in range(tools):
        cid = f"toolu_{_hex(16)}"
        name = ["Read", "Bash", "Edit", "Grep"][t % 4]
        if name == "Bash":
            inp = {"command": f"npm test -- {R.choice(WORDS)}", "description": sentence(5)}
            out = "\n".join(f" ✓ {sentence(7)} ({R.randint(1, 90)} ms)" for _ in range(30))
        elif name == "Edit":
            inp = {
                "file_path": f"src/{R.choice(WORDS)}/{R.choice(WORDS)}.ts",
                "old_string": "\n".join(sentence(8) for _ in range(6)),
                "new_string": "\n".join(sentence(8) for _ in range(8)),
            }
            out = "The file has been updated."
        elif name == "Read":
            inp = {"file_path": f"src/{R.choice(WORDS)}/{R.choice(WORDS)}.ts"}
            out = "\n".join(f"{i:5d}\t{sentence(9)}" for i in range(1, 120))
        else:
            inp = {"pattern": R.choice(WORDS), "path": "src", "output_mode": "content"}
            out = "\n".join(
                f"src/{R.choice(WORDS)}.ts:{R.randint(1, 900)}: {sentence(6)}" for _ in range(25)
            )
        put("tool_call", {"turn_id": turn, "call_id": cid, "name": name, "input": inp})
        put(
            "tool_result",
            {
                "turn_id": turn,
                "call_id": cid,
                "output": out,
                "is_error": False,
                "duration_ms": R.randint(20, 5000),
            },
        )
        if t % 5 == 4:
            put(
                "assistant_text",
                {"turn_id": turn, "message_id": _hex(12), "text": sentence(25)},
            )
    put(
        "assistant_text",
        {"turn_id": turn, "message_id": _hex(12), "text": markdown_answer(big)},
    )
    put(
        "context_usage",
        {"turn_id": turn, "used": R.randint(20_000, 180_000), "window": 200_000, "model": model},
    )
    put(
        "turn_finished",
        {
            "turn_id": turn,
            "status": "done",
            "duration_ms": R.randint(4000, 400_000),
            "usage": {
                "input_tokens": R.randint(1000, 90000),
                "output_tokens": R.randint(200, 9000),
            },
            "error": None,
            "cost_usd": 0.0,
        },
    )
    return ts, n


def editor_profile(root: Path) -> None:
    """One offline conversation whose links exercise the real editor entry point."""
    project = root / "projects" / "Palette"
    project.mkdir(parents=True)
    files = {
        "greeting.ts": (
            "// Welcome a reader\nconst count = 42;\nexport function greet(name: string) {\n"
            "  /* A message\n     across lines */\n  return `Hello ${name}`;\n}\n"
        ),
        "hello.py": '# Report a total\ndef total(value=42):\n    return f"Total {value}"\n',
        "hello.c": (
            "#include <stdio.h>\n\n/* My first program\n   in C. */\nint main(void) {\n"
            "    const int lessons = 3;\n"
            '    printf("Hello, world! Lesson %d.\\n", lessons);\n'
            "    return 0;\n}\n"
        ),
        "plain.unknown": "plain text\n",
        "large.ts": (
            "/* A note\n"
            + "Inside a comment\n" * 24_998
            + "Target line 25000\n"
            + "Inside a comment\n" * 24_999
            + "*/\n"
        ),
    }
    for name, text in files.items():
        (project / name).write_text(text, encoding="utf-8")
    make_project(root, "Palette", 0)
    (root / "seed.json").write_text(json.dumps({"projects": [str(project)]}), encoding="utf-8")
    store = AgentChatStore(root / "data" / "agent_chat.db")
    session = store.create_session(
        provider="local",
        model="test",
        effort="",
        cwd=str(project),
        title="Reading source files",
        surface="agent",
    )
    links = "\n".join(f"- [{name}]({name})" for name in files)
    links += "\n- [Deep link](large.ts:25000)"
    events = [
        ("user_message", {"text": "Which files are present?"}),
        ("turn_started", {"turn_id": "1"}),
        ("assistant_text", {"turn_id": "1", "message_id": "1", "text": links}),
        ("turn_finished", {"turn_id": "1", "status": "done"}),
    ]
    for index, (kind, payload) in enumerate(events):
        store.append_event(
            session.session_id,
            {"kind": kind, "payload": payload, "ts_ms": int(time.time() * 1000) - 1000 + index},
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--editor", action="store_true", help="small editor benchmark fixture")
    ap.add_argument("--threads", type=int, default=460)
    ap.add_argument(
        "--lead-turns",
        type=int,
        default=150,
        help="turns in the assistant's one conversation on the front page",
    )
    args = ap.parse_args()
    root = Path(args.root).resolve()
    if args.editor:
        editor_profile(root)
        return
    projects = [
        make_project(root, name, files)
        for name, files in (
            ("atlas-web", 1800),
            ("billing-service", 600),
            ("docs-site", 250),
            ("infra-tools", 120),
            ("mobile-app", 900),
        )
    ]

    store = AgentChatStore(root / "data" / "agent_chat.db")
    store._conn.execute("PRAGMA synchronous=OFF")  # seeding only: 80k commits
    now = int(time.time() * 1000)
    made: list[dict] = []
    total = 0
    # Thread sizes: most small, some medium, a few very long (like real coding threads).
    sizes: list[
        tuple[int, int, bool, int]
    ] = []  # (turns, tools per turn, big answers, subagents in last turn)
    for i in range(args.threads):
        if i < 6:
            sizes.append((100, 12, True, 3))  # very long: ~3300 events
        elif i < 40:
            sizes.append((20, 10, True, 2 if i % 3 == 0 else 0))
        elif i < 160:
            sizes.append((10, 6, i % 2 == 0, 0))
        else:
            sizes.append((4, 4, False, 0))
    for i, (turns, tools, big, subs) in enumerate(sizes):
        project = projects[i % len(projects)] if i % 9 else projects[0]
        provider, model = (
            ("claude-api", "claude-fable-5-2") if i % 4 else ("openai-codex", "gpt-5.5")
        )
        s = store.create_session(
            provider=provider,
            model=model,
            effort="high",
            cwd=str(project),
            title="",
            surface="agent",
        )
        ts = now - (i + 1) * 37 * 60_000 - turns * 120_000
        n_events = 0
        for t in range(turns):
            ts, n = add_turn(
                store,
                s.session_id,
                ts,
                tools=tools,
                big=big,
                subagents=subs if t == turns - 1 else 0,
                provider=provider,
                model=model,
            )
            n_events += n
        total += n_events
        made.append(
            {
                "session_id": s.session_id,
                "project": project.name,
                "events": n_events,
                "turns": turns,
                "subagents": subs,
            }
        )
    # The lead (assistant) conversation on the front page: one long chat.
    lead = store.create_session(
        provider="claude-api",
        model="claude-fable-5-2",
        effort="high",
        cwd=str(root / "home" / ".dodaios-data" / "chat-workspace"),
        title="",
        surface="jarvis",
    )
    ts = now - 14 * 24 * 3600_000
    lead_events = 0
    for t in range(args.lead_turns):
        ts, n = add_turn(store, lead.session_id, ts, tools=t % 3, big=t % 4 == 0)
        lead_events += n
    store.set_lead_session_id(lead.session_id)
    store.close()
    out = {
        "projects": [str(p) for p in projects],
        "threads": made,
        "lead": {"session_id": lead.session_id, "events": lead_events},
        "total_thread_events": total,
    }
    (root / "seed.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(
        f"projects={len(projects)} threads={len(made)} "
        f"thread_events={total} lead_events={lead_events}"
    )


if __name__ == "__main__":
    main()
