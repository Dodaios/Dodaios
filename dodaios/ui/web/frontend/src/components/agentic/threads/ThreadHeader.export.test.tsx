import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EMPTY_TIMELINE, reduceEvents } from "@/components/agentchat/reduce";
import type { AgentChatCatalog, AgentChatSession } from "@/lib/agentChatApi";
import { formatTimestamp } from "@/lib/conversationMarkdown";
import { useEventStore } from "@/store/events";

vi.mock("../PaneChangesDialog", () => ({ PaneChangesDialog: () => null }));
vi.mock("../useSessionGitHub", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../useSessionGitHub")>()),
  useThreadGitHub: () => ({ status: null, pending: false }),
}));
vi.mock("../usePaneDoneGate", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../usePaneDoneGate")>()),
  usePaneDoneGate: () => null,
}));
// The desktop app writes the file itself; a browser takes a download.
const shell = vi.hoisted(() => ({ native: true }));
vi.mock("@/hooks/useCapabilities", () => {
  const caps = () => ({ native_file_actions: shell.native, platform: "darwin" as const });
  return { loadCapabilities: () => Promise.resolve(caps()), useCapabilities: () => ({ data: caps() }) };
});

import { ThreadHeader } from "./ThreadHeader";
import { INTERNAL_MARKS, LOADED_EVENTS, STAMPED_MS, THREAD_EVENTS, THREAD_TITLE, expectedMarkdown } from "./exportThread.fixture";
import { useRecalledMessages } from "./recalledMessages";
import { useThreadChatStore } from "./threadModel";

const SESSION = {
  session_id: "s1",
  title: THREAD_TITLE,
  cli_title: "",
  provider: "claude",
  cwd: "/repo",
  running: false,
  pending_approvals: [],
} as unknown as AgentChatSession;

const CATALOG = { providers: [{ id: "claude", label: "Claude Code", runner: "claude-cli", agent: "claude" }] } as unknown as AgentChatCatalog;
const SAVED_PATH = "/Users/u/Downloads/Reverse a list.md";
/** The file in the zone of the machine that runs the test: what a real export stamps. */
const WHOLE_FILE = expectedMarkdown(STAMPED_MS.map((ms) => formatTimestamp(ms)));

interface Call { url: string; method: string; body: string }

/** The backend: the stored thread, and the desktop save route. */
function backend(options: { session?: number; save?: number; events?: typeof THREAD_EVENTS } = {}): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, method: init?.method ?? "GET", body: typeof init?.body === "string" ? init.body : "" });
    if (url === "/api/downloads/save") {
      const status = options.save ?? 200;
      return { ok: status === 200, status, json: async () => ({ saved_path: SAVED_PATH }) };
    }
    if (url.startsWith("/api/agentic-ide/git/file-stats")) {
      return { ok: true, status: 200, json: async () => ({ available: false, files: [] }) };
    }
    if (url.startsWith("/api/agentic-ide/git/inspect")) {
      return { ok: true, status: 200, json: async () => ({ is_repo: false, changes: [], insertions: 0, deletions: 0 }) };
    }
    const status = options.session ?? 200;
    return {
      ok: status === 200,
      status,
      json: async () => (status === 200 ? { session: SESSION, events: options.events ?? THREAD_EVENTS } : { detail: "session not found" }),
    };
  }));
  return calls;
}

function saves(calls: Call[]): { filename: string; text: string }[] {
  return calls.filter((call) => call.url === "/api/downloads/save").map((call) => {
    const sent = JSON.parse(call.body) as { filename: string; content_b64: string };
    const bytes = Uint8Array.from(atob(sent.content_b64), (char) => char.charCodeAt(0));
    return { filename: sent.filename, text: new TextDecoder().decode(bytes) };
  });
}

/** A browser's download: the name on the link that was clicked, and the file behind it. */
function browserDownloads(): { names: string[]; blobs: Blob[] } {
  const seen = { names: [] as string[], blobs: [] as Blob[] };
  const url = URL as unknown as Record<string, unknown>;
  url.createObjectURL = vi.fn((blob: Blob) => { seen.blobs.push(blob); return "blob:stub"; });
  url.revokeObjectURL = vi.fn();
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function click(this: HTMLAnchorElement) {
    seen.names.push(this.download);
  });
  return seen;
}

function blobText(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsText(blob);
  });
}

const toasts = () => useEventStore.getState().toasts;
const exportButton = () => screen.getByRole("button", { name: "Export as Markdown" }) as HTMLButtonElement;

function open() {
  render(<ThreadHeader session={SESSION} projectId="p1" folder="/repo" workspaceId="w1" />);
}

describe("ThreadHeader: Export as Markdown", () => {
  beforeEach(() => {
    shell.native = true;
    useEventStore.setState({ toasts: [] });
    useRecalledMessages.setState({ bySession: {} });
    // The window holds the newest exchange only: the earlier messages were never read into it.
    useThreadChatStore.setState({
      sessions: [], catalog: CATALOG, activeSessionId: "s1", activeSession: SESSION,
      timeline: reduceEvents(EMPTY_TIMELINE, LOADED_EVENTS),
    });
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("saves the whole conversation as one .md file, the messages the window never loaded too", async () => {
    const loaded = JSON.stringify(useThreadChatStore.getState().timeline.items);
    expect(loaded).toContain("Thanks!");
    expect(loaded).not.toContain("How do I reverse a list in Python?");
    const calls = backend();
    open();

    fireEvent.click(exportButton());
    await waitFor(() => expect(saves(calls)).toHaveLength(1));

    // Every stored event was asked for: no `tail` that would cut the old ones off.
    expect(calls.filter((call) => call.method === "GET").map((call) => call.url)).toEqual(["/api/agent-chat/sessions/s1"]);
    const [file] = saves(calls);
    expect(file.filename).toBe("Reverse a list.md");
    // The title first, then every message in order, each under its speaker and its time.
    expect(file.text).toBe(WHOLE_FILE);
    expect(file.text.startsWith("# Reverse a list\n\n## You — ")).toBe(true);
    expect(file.text).toContain("```python\nitems = [1, 2, 3]\nprint(items[::-1])  # [3, 2, 1]\n```");
    for (const mark of INTERNAL_MARKS) expect(file.text).not.toContain(mark);
    // A full stamp on every message that has a time; none made up for the one without.
    const headings = file.text.split("\n").filter((line) => line.startsWith("## "));
    expect(headings.filter((line) => / — \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} UTC(?:[+-]\d{2}:\d{2})?$/.test(line))).toHaveLength(7);
    expect(headings.filter((line) => line === "## You")).toHaveLength(1);
    expect(file.text).toContain("\n\n## You\n\nAnd in place?\n\n");

    // The desktop app says where the file is.
    await waitFor(() => expect(toasts()).toHaveLength(1));
    expect(toasts()[0]).toMatchObject({ kind: "success", filePath: SAVED_PATH, filename: "Reverse a list.md" });
    expect(exportButton().disabled).toBe(false);
  });

  it("hands a browser the same file as a download", async () => {
    shell.native = false;
    const calls = backend();
    const downloads = browserDownloads();
    open();

    fireEvent.click(exportButton());
    await waitFor(() => expect(downloads.names).toEqual(["Reverse a list.md"]));

    expect(saves(calls)).toHaveLength(0);
    expect(downloads.blobs).toHaveLength(1);
    expect(downloads.blobs[0].type).toBe("text/markdown;charset=utf-8");
    expect(await blobText(downloads.blobs[0])).toBe(WHOLE_FILE);
    expect(toasts().filter((toast) => toast.kind === "error")).toHaveLength(0);
  });

  it("saves one file for a double click, and says it is busy meanwhile", async () => {
    const calls = backend();
    open();

    fireEvent.click(exportButton());
    expect(exportButton().getAttribute("aria-busy")).toBe("true");
    expect(exportButton().disabled).toBe(true);
    fireEvent.click(exportButton());
    await waitFor(() => expect(exportButton().disabled).toBe(false));

    expect(saves(calls)).toHaveLength(1);
    expect(exportButton().getAttribute("aria-busy")).toBeNull();
  });

  it("is in the header's menu too", async () => {
    const calls = backend();
    open();

    fireEvent.click(screen.getByTestId("thread-header-more"));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Export as Markdown" }));
    await waitFor(() => expect(saves(calls)).toHaveLength(1));
    expect(saves(calls)[0].text).toBe(WHOLE_FILE);
  });

  it("names the agent by its provider's label, or by a plain word while none is known", async () => {
    // A provider without a mark of its own (an API model) still has a name.
    useThreadChatStore.setState({ catalog: { providers: [{ id: "claude", label: "Anthropic API", runner: "api", agent: "" }] } as unknown as AgentChatCatalog });
    const calls = backend();
    open();
    fireEvent.click(exportButton());
    await waitFor(() => expect(saves(calls)).toHaveLength(1));
    expect(saves(calls)[0].text).toContain("\n\n## Anthropic API — ");
    cleanup();

    useThreadChatStore.setState({ catalog: null });
    open();
    fireEvent.click(exportButton());
    await waitFor(() => expect(saves(calls)).toHaveLength(2));
    expect(saves(calls)[1].text).toContain("\n\n## Agent — ");
    expect(saves(calls)[1].text).not.toContain("## Anthropic API");
  });

  it("leaves out a message the person took back, with its answer", async () => {
    useRecalledMessages.setState({ bySession: { s1: ["u-18"] } });
    const calls = backend();
    open();

    fireEvent.click(exportButton());
    await waitFor(() => expect(saves(calls)).toHaveLength(1));

    const text = saves(calls)[0].text;
    expect(text).not.toContain("Thanks!");
    expect(text).not.toContain("You're welcome.");
    expect(text).toContain("Anything else?");
  });

  it("says so when the conversation cannot be read, and saves nothing", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => {});
    const calls = backend({ session: 500 });
    const downloads = browserDownloads();
    open();

    fireEvent.click(exportButton());
    await waitFor(() => expect(toasts()).toHaveLength(1));

    expect(toasts()[0].kind).toBe("error");
    expect(toasts()[0].message).toBe("Reverse a list could not be exported. Nothing was saved; try again.");
    expect(saves(calls)).toHaveLength(0);
    expect(downloads.names).toHaveLength(0);
    // The control is ready for the next try.
    expect(exportButton().disabled).toBe(false);
  });

  it("says so when the desktop app cannot write the file, instead of a download the window drops", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => {});
    const calls = backend({ save: 500 });
    const downloads = browserDownloads();
    open();

    fireEvent.click(exportButton());
    await waitFor(() => expect(toasts()).toHaveLength(1));

    expect(toasts()[0].kind).toBe("error");
    expect(saves(calls)).toHaveLength(1);
    expect(downloads.names).toHaveLength(0);
  });

  it("redacts secrets, home paths, and emails by default during Markdown export", async () => {
    const apiKey = ["sk", "proj", "a1b2c3d4e5f6g7h8i9j0k1l2"].join("-");
    const ghPat = ["ghp", "abcdef1234567890abcdef1234567890"].join("_");
    const bearer = ["Bearer", "tok_1234567890abcdef"].join(" ");
    const sensitive = [
      {
        seq: 1,
        ts_ms: STAMPED_MS[0],
        kind: "user_message" as const,
        payload: {
          text: `Check C:\\Users\\alice\\repo, /Users/alice/app, /home/alice/work with ${apiKey} and alice@example.com`,
        },
      },
      { seq: 2, ts_ms: STAMPED_MS[0] + 1_000, kind: "turn_started" as const, payload: { turn_id: "t1" } },
      {
        seq: 3,
        ts_ms: STAMPED_MS[1],
        kind: "assistant_text" as const,
        payload: { turn_id: "t1", message_id: "m1", text: `Done using ${ghPat} and ${bearer}.` },
      },
    ];
    const calls = backend({ events: sensitive });
    open();

    fireEvent.click(exportButton());
    await waitFor(() => expect(saves(calls)).toHaveLength(1));

    const exported = saves(calls)[0].text;
    for (const leaked of [apiKey, ghPat, "tok_1234567890abcdef", "alice", "alice@example.com"]) {
      expect(exported).not.toContain(leaked);
    }
    expect(exported).toContain(String.raw`~\repo`);
    expect(exported).toContain("~/app");
    expect(exported).toContain("~/work");
    expect(exported).toContain("[redacted-email]");
  });

  it("opens the lazy Share run summary dialog from the header button and menu", async () => {
    backend();
    open();

    fireEvent.click(screen.getByTestId("thread-header-share-run"));
    const preview = (await screen.findByTestId("share-run-preview")) as HTMLTextAreaElement;
    expect(preview.value).toContain("# Reverse a list");
    expect(preview.value).toContain("Claude Code");
    expect(preview.value).toContain("Run with Dodaios");
    expect((screen.getByTestId("share-run-redact-toggle") as HTMLInputElement).checked).toBe(true);

    // Close and reopen via the header's More menu.
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByTestId("share-run-dialog")).toBeNull());

    fireEvent.click(screen.getByTestId("thread-header-more"));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Share run summary" }));
    expect(await screen.findByTestId("share-run-dialog")).toBeTruthy();
  });
});
