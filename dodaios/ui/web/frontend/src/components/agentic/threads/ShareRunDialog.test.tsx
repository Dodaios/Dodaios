import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AgentChatEvent, AgentChatSession } from "@/lib/agentChatApi";
import type { TeamThread } from "@/lib/teamThreadsApi";
import { useEventStore } from "@/store/events";
import { ShareRunDialog } from "./ShareRunDialog";

const mocks = vi.hoisted(() => ({
  copy: vi.fn<(text: string) => Promise<boolean>>(async () => true),
  native: true,
}));

vi.mock("@/lib/clipboard", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/clipboard")>()),
  robustCopy: (text: string) => mocks.copy(text),
}));

vi.mock("@/hooks/useCapabilities", () => ({
  loadCapabilities: () => Promise.resolve({ native_file_actions: mocks.native, platform: "linux" as const }),
}));

// Built dynamically so no credential-shaped literal sits in the source tree.
const SECRET_KEY = ["sk", "proj", "z9y8x7w6".repeat(3)].join("-");
const SECRET_GH = ["ghp", "9a8b7c6d5e4f3g2h1i0j9k8l7m6n5o4p"].join("_");
const BEARER_VALUE = "abc123def456ghi789jkl";

const SESSION = {
  session_id: "s-share-1",
  title: "Fix discount rounding",
  cli_title: "",
  provider: "claude",
  model: "claude-sonnet-4-6",
  cwd: "/home/alice/playground",
  outcome: "done",
  running: false,
} as unknown as AgentChatSession;

const EVENTS: AgentChatEvent[] = [
  {
    seq: 1,
    ts_ms: 1_000,
    kind: "user_message",
    payload: {
      text: `Fix pricing.py in C:\\Users\\alice\\repo with ${SECRET_KEY} and notify alice@example.com`,
    },
  },
  {
    seq: 2,
    ts_ms: 2_000,
    kind: "turn_started",
    payload: { turn_id: "t1", provider: "claude", model: "claude-sonnet-4-6" },
  },
  {
    seq: 3,
    ts_ms: 3_000,
    kind: "turn_files",
    payload: {
      turn_id: "t1",
      files: [{ path: "pricing.py", folder: "/home/alice/playground", added: 9, removed: 3 }],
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
      text: `Fixed rounding in /Users/alice/playground/pricing.py (verified with Bearer ${BEARER_VALUE}).`,
    },
  },
];

const TEAM_THREAD: TeamThread = {
  team_id: "team-share-1",
  title: "Add retry with backoff",
  task: `Add backoff in /home/alice/shop/app.py for alice@example.com`,
  cwd: "/home/alice/shop",
  mode: "peers",
  state: "done",
  phase: "done",
  reason: "",
  note: "",
  limits: { max_minutes: 60, max_turns: 20, plan_rounds: 3, review_rounds: 3, turn_minutes: 20, max_cost_usd: 0 },
  usage: { elapsed_ms: 60_000, turns: 4, cost_usd: 0, cost_partial: false },
  rounds: { plan: 1, review: 1 },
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
      role: "",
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
      role: "",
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
      payload: { text: `Built retry helper (${SECRET_GH}).`, files: ["app.py", "test_app.py"], stat: "2 files" },
    },
  ],
  issues: [],
  created_ms: 1_000,
  updated_ms: 2_000,
};

interface SavedCall {
  filename: string;
  text: string;
}

function stubFetch(options: { sessionStatus?: number; gitStats?: { path: string; added: number; removed: number }[] } = {}) {
  const saved: SavedCall[] = [];
  let sessionAttempts = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/downloads/save") {
        const body = JSON.parse(String(init?.body ?? "{}")) as { filename: string; content_b64: string };
        const bytes = Uint8Array.from(atob(body.content_b64), (c) => c.charCodeAt(0));
        saved.push({ filename: body.filename, text: new TextDecoder().decode(bytes) });
        return { ok: true, json: async () => ({ saved_path: `/tmp/${body.filename}` }) };
      }
      if (url.startsWith("/api/agentic-ide/git/file-stats")) {
        return { ok: true, json: async () => ({ available: Boolean(options.gitStats?.length), files: options.gitStats ?? [] }) };
      }
      if (url.startsWith("/api/agentic-ide/git/inspect")) {
        return { ok: true, json: async () => ({ is_repo: false, changes: [], insertions: 0, deletions: 0 }) };
      }
      sessionAttempts += 1;
      const status = options.sessionStatus ?? 200;
      if (status !== 200 && sessionAttempts === 1) {
        return { ok: false, status, json: async () => ({ detail: "boom" }) };
      }
      return { ok: true, json: async () => ({ session: SESSION, events: EVENTS }) };
    }),
  );
  return { saved };
}

describe("ShareRunDialog", () => {
  beforeEach(() => {
    mocks.copy.mockReset().mockResolvedValue(true);
    mocks.native = true;
    useEventStore.setState({ toasts: [] });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("previews a redacted single-thread summary, toggles redaction, enforces redaction on copy/save, and switches to full conversation", async () => {
    const { saved } = stubFetch();
    render(
      <ShareRunDialog
        open
        onOpenChange={() => {}}
        target={{
          kind: "thread",
          session: SESSION,
          title: "Fix discount rounding",
          folder: "/home/alice/playground",
          agentLabel: "Claude Code",
          providerLabels: { claude: "Claude Code" },
        }}
      />,
    );

    const preview = (await screen.findByTestId("share-run-preview")) as HTMLTextAreaElement;
    const toggle = screen.getByTestId("share-run-redact-toggle") as HTMLInputElement;

    expect(toggle.checked).toBe(true);
    expect(preview.value).toContain("# Fix discount rounding");
    expect(preview.value).toContain("Claude Code (`claude-sonnet-4-6`)");
    expect(preview.value).toContain("- `pricing.py` (+9 / -3)");
    expect(preview.value).toContain("Run with Dodaios");
    expect(preview.value).not.toContain(SECRET_KEY);
    expect(preview.value).not.toContain(BEARER_VALUE);
    expect(preview.value).not.toContain("alice");
    expect(screen.getByTestId("share-run-redact-status").textContent).toContain("Privacy redaction active:");

    // Turning redaction OFF reveals raw content and displays a clear warning.
    fireEvent.click(toggle);
    expect(toggle.checked).toBe(false);
    expect(preview.value).toContain(SECRET_KEY);
    expect(preview.value).toContain("alice@example.com");
    expect(screen.getByTestId("share-run-redact-status").textContent).toContain("Redaction is off");

    // Turning redaction back ON masks everything again.
    fireEvent.click(toggle);
    expect(preview.value).not.toContain(SECRET_KEY);
    expect(preview.value).not.toContain("alice");

    // Even if the user pastes a new secret into the editable preview, Copy enforces redaction before writing.
    fireEvent.change(preview, { target: { value: `${preview.value}\nExtra: ${SECRET_GH} /home/alice/secret` } });
    expect(screen.getByTestId("share-run-reset")).toBeTruthy();

    fireEvent.click(screen.getByTestId("share-run-copy"));
    await waitFor(() => expect(mocks.copy).toHaveBeenCalledTimes(1));
    const copiedText = mocks.copy.mock.calls[0][0];
    expect(copiedText).not.toContain(SECRET_GH);
    expect(copiedText).not.toContain("alice");
    expect(copiedText).toContain("~/secret");

    // Save .md writes the redacted Markdown file via /api/downloads/save.
    fireEvent.click(screen.getByTestId("share-run-save"));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0].filename).toBe("Fix discount rounding-summary.md");
    expect(saved[0].text).not.toContain(SECRET_GH);
    expect(saved[0].text).not.toContain("alice");

    // Switching to Full conversation previews the redacted transcript.
    fireEvent.click(screen.getByTestId("share-run-tab-transcript"));
    expect(preview.value).toContain("## You");
    expect(preview.value).toContain("## Claude Code");
    expect(preview.value).not.toContain(SECRET_KEY);
    expect(preview.value).not.toContain("alice");
  });

  it("shows an error alert when loading fails and recovers on Retry", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => {});
    stubFetch({ sessionStatus: 500 });

    render(
      <ShareRunDialog
        open
        onOpenChange={() => {}}
        target={{
          kind: "thread",
          session: SESSION,
          title: "Fix discount rounding",
          folder: "/home/alice/playground",
          agentLabel: "Claude Code",
        }}
      />,
    );

    expect(await screen.findByTestId("share-run-error")).toBeTruthy();
    expect((screen.getByTestId("share-run-copy") as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(screen.getByTestId("share-run-retry"));
    const preview = (await screen.findByTestId("share-run-preview")) as HTMLTextAreaElement;
    expect(preview.value).toContain("# Fix discount rounding");
  });

  it("builds and saves a redacted team-thread run summary with Git diff stats", async () => {
    const { saved } = stubFetch({
      gitStats: [
        { path: "app.py", added: 18, removed: 4 },
        { path: "test_app.py", added: 12, removed: 0 },
      ],
    });

    render(
      <ShareRunDialog
        open
        onOpenChange={() => {}}
        target={{
          kind: "team",
          thread: TEAM_THREAD,
          folder: "/home/alice/shop",
        }}
      />,
    );

    const preview = (await screen.findByTestId("share-run-preview")) as HTMLTextAreaElement;
    expect(screen.queryByTestId("share-run-tab-transcript")).toBeNull();
    expect(preview.value).toContain("# Add retry with backoff");
    expect(preview.value).toContain("Claude (`claude-sonnet-4-6`), Codex (`gpt-5.4`)");
    expect(preview.value).toContain("## Changed files (2 files, +30 / -4)");
    expect(preview.value).toContain("Run with Dodaios");
    expect(preview.value).not.toContain(SECRET_GH);
    expect(preview.value).not.toContain("alice");

    fireEvent.click(screen.getByTestId("share-run-save"));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0].filename).toBe("Add retry with backoff-summary.md");
    expect(saved[0].text).not.toContain(SECRET_GH);
    expect(saved[0].text).not.toContain("alice");
  });
});
