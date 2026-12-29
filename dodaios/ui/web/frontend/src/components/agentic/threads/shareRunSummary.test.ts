import { afterEach, describe, expect, it, vi } from "vitest";
import type { AgentChatEvent, AgentChatSession } from "@/lib/agentChatApi";
import type { TeamThread } from "@/lib/teamThreadsApi";
import {
  REDACT_EMAIL_MASK,
  REDACT_SECRET_MASK,
  SHARE_FOOTER_TEXT,
  anonymizeHomePaths,
  buildSingleThreadRunSummary,
  buildTeamThreadRunSummary,
  redactEmails,
  redactShareText,
} from "./shareRunSummary";
import { exportThreadMarkdown, formatThreadMarkdown } from "./exportThread";

vi.mock("@/hooks/useCapabilities", () => ({
  loadCapabilities: () => Promise.resolve({ native_file_actions: true, platform: "linux" as const }),
}));

// Built dynamically at runtime so no credential-shaped literal sits in the source tree.
const SK_STANDARD = ["sk", "1a2b3c4d5e6f7g8h9i0j1k2l"].join("-");
const SK_PROJECT = ["sk", "proj", "q7r8s9t0".repeat(3)].join("-");
const SK_ANT = ["sk", "ant", "api03", "m1n2o3p4q5r6s7t8u9v0"].join("-");
const GH_PAT = ["ghp", "1a2b3c4d5e6f7g8h9i0j1k2l3m4n5o6p"].join("_");
const GH_FINE_PAT = ["github", "pat", "11ABCDEF0123456789", "abcdef01234567890123"].join("_");
const BEARER_RAW = "tok9f8e7d6c5b4a3210xyz";
const BEARER_HEADER = `Bearer ${BEARER_RAW}`;
const SHORT_BEARER = ["Bearer", "tok_1234abcd"].join(" ");
const PEM_BLOCK = [
  "-----BEGIN " + "PRIVATE KEY-----",
  "MIIEvgIBADANBgkqhkiG9w0BAQEFAASCBKgwggSkAgEAAoIBAQC",
  "-----END " + "PRIVATE KEY-----",
].join("\n");

const WIN_PATH = String.raw`C:\Users\alice\projects\shop\pricing.py`;
const WIN_SLASH_PATH = "C:/Users/alice/projects/shop/pricing.py";
const WIN_ESCAPED_PATH = String.raw`C:\\Users\\alice\\projects\\shop`;
const MAC_PATH = "/Users/alice/dev/shop/app.ts";
const LINUX_PATH = "/home/alice/work/shop/test_pricing.py";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("shareRunSummary privacy redaction", () => {
  it("strips 100% of sk-..., ghp_..., Bearer ..., private keys, home paths, and emails", () => {
    const sample = [
      `OPENAI_API_KEY=${SK_STANDARD}`,
      `Project key: ${SK_PROJECT}`,
      `Anthropic key: ${SK_ANT}`,
      `GitHub token: ${GH_PAT} and ${GH_FINE_PAT}`,
      `Header: Authorization: ${BEARER_HEADER}`,
      `Short token: ${SHORT_BEARER}`,
      `Remote: https://alice:supersecret99@git.example.com/org/repo.git`,
      PEM_BLOCK,
      `Windows: ${WIN_PATH}`,
      `Windows slash: ${WIN_SLASH_PATH}`,
      `Windows JSON: "${WIN_ESCAPED_PATH}"`,
      `macOS: ${MAC_PATH} and file://${MAC_PATH}`,
      `Linux: ${LINUX_PATH} and PATH=/home/alice/.local/bin:/usr/bin`,
      `Email: alice@example.com, <alice.smith+dev@sub.company.co.uk>, mailto:bob@corp.org, end alice@example.org.`,
    ].join("\n");

    const { text, counts } = redactShareText(sample);

    // Zero leakage of any secret, username in home path, or email address.
    for (const leaked of [
      SK_STANDARD,
      SK_PROJECT,
      SK_ANT,
      GH_PAT,
      GH_FINE_PAT,
      BEARER_RAW,
      "tok_1234abcd",
      "supersecret99",
      "MIIEvgIBADAN",
      "alice",
      "alice@example.com",
      "alice.smith+dev@sub.company.co.uk",
      "bob@corp.org",
      "alice@example.org",
    ]) {
      expect(text).not.toContain(leaked);
    }

    expect(text).toContain(REDACT_SECRET_MASK);
    expect(text).toContain(String.raw`~\projects\shop\pricing.py`);
    expect(text).toContain("~/projects/shop/pricing.py");
    expect(text).toContain(String.raw`~\\projects\\shop`);
    expect(text).toContain("~/dev/shop/app.ts");
    expect(text).toContain("~/work/shop/test_pricing.py");
    expect(text).toContain("PATH=~/.local/bin:/usr/bin");
    expect(text).toContain(`${REDACT_EMAIL_MASK}.`);

    expect(counts.secrets).toBeGreaterThanOrEqual(8);
    expect(counts.paths).toBeGreaterThanOrEqual(7);
    expect(counts.emails).toBe(4);
    expect(counts.total).toBe(counts.secrets + counts.paths + counts.emails);
  });

  it("preserves public/system paths, URLs, npm scopes, package versions, and normal prose", () => {
    expect(anonymizeHomePaths(String.raw`C:\Users\Public\shared.txt`)).toEqual({
      text: String.raw`C:\Users\Public\shared.txt`,
      count: 0,
    });
    expect(anonymizeHomePaths("/Users/Shared/data /srv/home/bob https://example.com/home/alice")).toEqual({
      text: "/Users/Shared/data /srv/home/bob https://example.com/home/alice",
      count: 0,
    });
    expect(redactEmails("Use @radix-ui/react-dialog with react@18.3.1 in the app.")).toEqual({
      text: "Use @radix-ui/react-dialog with react@18.3.1 in the app.",
      count: 0,
    });
    const prose = "Use bearer authentication for the API endpoint.";
    expect(redactShareText(prose)).toEqual({
      text: prose,
      counts: { secrets: 0, paths: 0, emails: 0, total: 0 },
    });
  });
});

describe("buildSingleThreadRunSummary", () => {
  const session = {
    session_id: "s-run-1",
    title: "Fix discount rounding",
    cli_title: "",
    provider: "claude",
    model: "claude-sonnet-4-6",
    cwd: "/home/alice/playground",
    outcome: "done",
    running: false,
  } as unknown as AgentChatSession;

  const events: AgentChatEvent[] = [
    {
      seq: 1,
      ts_ms: 1_000,
      kind: "user_message",
      payload: {
        text: `Fix pricing.py in ${LINUX_PATH} and test with ${SK_STANDARD}. Contact alice@example.com if stuck.`,
      },
    },
    {
      seq: 2,
      ts_ms: 2_000,
      kind: "turn_started",
      payload: { turn_id: "t1", provider: "claude", model: "claude-sonnet-4-6", runner: "claude-cli" },
    },
    {
      seq: 3,
      ts_ms: 3_000,
      kind: "turn_files",
      payload: {
        turn_id: "t1",
        files: [
          { path: "pricing.py", folder: "/home/alice/playground", added: 8, removed: 4 },
          { path: "test_pricing.py", folder: "/home/alice/playground", added: 6, removed: 0 },
        ],
        undone: [],
        partial: false,
      },
    },
    {
      seq: 4,
      ts_ms: 4_000,
      kind: "assistant_text",
      payload: {
        turn_id: "t1",
        message_id: "m1",
        text: `Updated pricing.py in ${MAC_PATH} and verified against ${GH_PAT}. All 4 tests pass.`,
      },
    },
    { seq: 5, ts_ms: 5_000, kind: "turn_finished", payload: { turn_id: "t1", status: "done" } },
  ];

  it("includes task, agents/models, changed files with diff stats, result, footer, and redacts by default", () => {
    const built = buildSingleThreadRunSummary({
      session,
      events,
      title: "Fix discount rounding",
      folder: "/home/alice/playground",
      agentLabel: "Claude Code",
      providerLabels: { claude: "Claude Code" },
    });

    expect(built.markdown).toContain("# Fix discount rounding");
    expect(built.markdown).toContain("**Agents:** Claude Code (`claude-sonnet-4-6`)");
    expect(built.markdown).toContain("**Status:** Done");
    expect(built.markdown).toContain("## Changed files (2 files, +14 / -4)");
    expect(built.markdown).toContain("- `pricing.py` (+8 / -4)");
    expect(built.markdown).toContain("- `test_pricing.py` (+6 / -0)");
    expect(built.markdown).toContain("All 4 tests pass.");
    expect(built.markdown).toContain(SHARE_FOOTER_TEXT);

    expect(built.markdown).not.toContain(SK_STANDARD);
    expect(built.markdown).not.toContain(GH_PAT);
    expect(built.markdown).not.toContain("alice");
    expect(built.markdown).not.toContain("alice@example.com");
    expect(built.markdown).toContain("~/work/shop/test_pricing.py");
    expect(built.markdown).toContain("~/dev/shop/app.ts");
    expect(built.markdown).toContain(REDACT_EMAIL_MASK);
    expect(built.redaction.total).toBeGreaterThanOrEqual(5);
  });

  it("falls back to Git numstat when turn events carry no line counts and supports redact: false", () => {
    const bareEvents: AgentChatEvent[] = [
      { seq: 1, ts_ms: 1_000, kind: "user_message", payload: { text: `Check ${WIN_PATH}` } },
      { seq: 2, ts_ms: 2_000, kind: "turn_started", payload: { turn_id: "t1", provider: "codex", model: "gpt-5.4" } },
      { seq: 3, ts_ms: 3_000, kind: "assistant_text", payload: { turn_id: "t1", message_id: "m1", text: "Done." } },
    ];
    const built = buildSingleThreadRunSummary({
      session: { ...session, provider: "codex", model: "gpt-5.4" },
      events: bareEvents,
      title: "Shell edit",
      folder: String.raw`C:\Users\alice\projects\shop`,
      providerLabels: { codex: "Codex" },
      gitFileStats: [{ path: "pricing.py", added: 10, removed: 2 }],
      redact: false,
    });

    expect(built.markdown).toContain("**Agents:** Codex (`gpt-5.4`)");
    expect(built.markdown).toContain("## Changed files (1 file, +10 / -2)");
    expect(built.markdown).toContain("- `pricing.py` (+10 / -2)");
    expect(built.markdown).toContain(WIN_PATH);
    expect(built.redaction.total).toBe(0);
    expect(built.detectedSensitive.paths).toBe(1);
  });
});

describe("buildTeamThreadRunSummary", () => {
  const teamThread: TeamThread = {
    team_id: "team-1",
    title: "Add HTTP retry",
    task: `Add backoff in ${WIN_PATH} using ${BEARER_HEADER} for bob@example.com`,
    cwd: "/Users/alice/dev/shop",
    mode: "planner_builder",
    state: "needs_input",
    phase: "review",
    reason: "review_disagreement",
    note: "",
    limits: { max_minutes: 60, max_turns: 20, plan_rounds: 3, review_rounds: 3, turn_minutes: 20, max_cost_usd: 0 },
    usage: { elapsed_ms: 120_000, turns: 6, cost_usd: 0, cost_partial: false },
    rounds: { plan: 1, review: 2 },
    builder: "m1",
    members: [
      {
        member_id: "m1",
        name: "Claude",
        provider: "claude",
        model: "claude-sonnet-4-6",
        effort: "high",
        family: "claude",
        session_id: "s-m1",
        state: "active",
        left_reason: "",
        working: false,
        since_ms: 0,
        waiting: false,
        role: "builder",
      },
      {
        member_id: "m2",
        name: "Codex",
        provider: "codex",
        model: "gpt-5.4",
        effort: "high",
        family: "openai",
        session_id: "s-m2",
        state: "active",
        left_reason: "",
        working: false,
        since_ms: 0,
        waiting: false,
        role: "reviewer",
      },
    ],
    plan: null,
    entries: [
      {
        seq: 1,
        ts_ms: 1_000,
        kind: "build",
        author: "m1",
        phase: "build",
        round: 1,
        payload: {
          text: `Implemented retry helper in ${LINUX_PATH} (token ${GH_PAT}).`,
          files: ["app.py", "test_app.py"],
          stat: "2 files",
        },
      },
    ],
    issues: [
      {
        seq: 2,
        stage: "review",
        round: 2,
        by: "m2",
        severity: "blocking",
        where: "app.py:12",
        issue: "Stop retrying on HTTP 404",
        fix: "Check status < 500",
        resolved: false,
      },
    ],
    created_ms: 1_000,
    updated_ms: 2_000,
  };

  it("formats participating team members, files with Git stats, open findings, footer, and redacts sensitive data", () => {
    const built = buildTeamThreadRunSummary({
      thread: teamThread,
      gitFileStats: [
        { path: "app.py", added: 22, removed: 5 },
        { path: "test_app.py", added: 15, removed: 0 },
      ],
    });

    expect(built.markdown).toContain("# Add HTTP retry");
    expect(built.markdown).toContain("Claude (`claude-sonnet-4-6`, builder), Codex (`gpt-5.4`, reviewer)");
    expect(built.markdown).toContain("## Changed files (2 files, +37 / -5)");
    expect(built.markdown).toContain("- `app.py` (+22 / -5)");
    expect(built.markdown).toContain("- `test_app.py` (+15 / -0)");
    expect(built.markdown).toContain("## Open findings");
    expect(built.markdown).toContain("app.py:12: Stop retrying on HTTP 404");
    expect(built.markdown).toContain(SHARE_FOOTER_TEXT);

    expect(built.markdown).not.toContain("alice");
    expect(built.markdown).not.toContain("bob@example.com");
    expect(built.markdown).not.toContain(BEARER_RAW);
    expect(built.markdown).not.toContain(GH_PAT);
    expect(built.redaction.total).toBeGreaterThanOrEqual(5);
  });
});

describe("exportThreadMarkdown redaction switch", () => {
  const sensitiveEvents: AgentChatEvent[] = [
    {
      seq: 1,
      ts_ms: 1_000,
      kind: "user_message",
      payload: {
        text: `Key ${SK_PROJECT}, PAT ${GH_PAT}, ${BEARER_HEADER}, paths ${WIN_PATH}, ${MAC_PATH}, ${LINUX_PATH}, email alice@example.com`,
      },
    },
    { seq: 2, ts_ms: 2_000, kind: "turn_started", payload: { turn_id: "t1" } },
    { seq: 3, ts_ms: 3_000, kind: "assistant_text", payload: { turn_id: "t1", message_id: "m1", text: "Checked." } },
  ];

  it("redacts secrets, home paths, and emails by default and allows opting out with redact: false", () => {
    const redacted = formatThreadMarkdown({
      sessionId: "s-sec",
      title: "Debug alice@example.com",
      agentLabel: "Claude Code",
      events: sensitiveEvents,
    });
    expect(redacted.redacted).toBe(true);
    expect(redacted.redaction.total).toBeGreaterThanOrEqual(7);
    expect(redacted.filename).not.toContain("alice@example.com");
    for (const secret of [SK_PROJECT, GH_PAT, BEARER_RAW, "alice", "alice@example.com"]) {
      expect(redacted.text).not.toContain(secret);
    }

    const raw = formatThreadMarkdown({
      sessionId: "s-sec",
      title: "Debug alice@example.com",
      agentLabel: "Claude Code",
      events: sensitiveEvents,
      redact: false,
    });
    expect(raw.redacted).toBe(false);
    expect(raw.text).toContain(SK_PROJECT);
    expect(raw.text).toContain(WIN_PATH);
    expect(raw.text).toContain("alice@example.com");
  });

  it("applies default-ON redaction when saving via exportThreadMarkdown", async () => {
    const savedBodies: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url === "/api/capabilities") {
          return { ok: true, json: async () => ({ native_file_actions: true, platform: "linux" }) };
        }
        if (url === "/api/downloads/save") {
          const parsed = JSON.parse(String(init?.body ?? "{}")) as { content_b64: string };
          const bytes = Uint8Array.from(atob(parsed.content_b64), (c) => c.charCodeAt(0));
          savedBodies.push(new TextDecoder().decode(bytes));
          return { ok: true, json: async () => ({ saved_path: "/tmp/out.md" }) };
        }
        return { ok: true, json: async () => ({ session: { session_id: "s-sec" }, events: sensitiveEvents }) };
      }),
    );

    const exported = await exportThreadMarkdown({
      sessionId: "s-sec",
      title: "Leak check",
      agentLabel: "Claude Code",
    });

    expect(exported.redacted).toBe(true);
    expect(savedBodies).toHaveLength(1);
    for (const leaked of [SK_PROJECT, GH_PAT, BEARER_RAW, "alice", "alice@example.com"]) {
      expect(savedBodies[0]).not.toContain(leaked);
    }
  });
});
