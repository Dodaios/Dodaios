import { act, cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ToolBlock, TurnBlock } from "@/components/agentchat/reduce";
import { WORK_ACT_INTERVAL_MS } from "@/components/pets/petWorking";
import { petKeys } from "@/hooks/usePets";
import { loadUiLocale, useI18nStore } from "@/i18n";
import deLocale from "@/i18n/locales/de.json";
import enLocale from "@/i18n/locales/en.json";
import type { PetsState } from "@/lib/petsApi";
import {
  DodaiosWorkingStatus,
  extractReasoningHeadline,
  formatWaitingForAgents,
  resolveLiveStatus,
  resolveLiveStatusLabel,
  resolveWorkCue,
} from "./DodaiosWorkingStatus";

afterEach(() => {
  cleanup();
  useI18nStore.getState().setUi("en", { push: false });
  vi.useRealTimers();
});

function makeTranslator(root: Record<string, unknown>): (key: string) => string {
  return (key: string) => {
    let cur: unknown = root;
    for (const part of key.split(".")) {
      if (cur && typeof cur === "object" && Object.prototype.hasOwnProperty.call(cur, part)) {
        cur = (cur as Record<string, unknown>)[part];
      } else {
        return key;
      }
    }
    return typeof cur === "string" ? cur : key;
  };
}

const enT = makeTranslator(enLocale as Record<string, unknown>);
const deT = makeTranslator(deLocale as Record<string, unknown>);

function runningTool(
  name: string,
  input: Record<string, unknown> = {},
  extra: Partial<ToolBlock> = {},
): ToolBlock {
  return {
    kind: "tool",
    callId: `c-${name}`,
    name,
    input,
    output: null,
    isError: false,
    durationMs: null,
    approval: null,
    startedMs: 1_000,
    ...extra,
  };
}

function doneTool(
  name: string,
  input: Record<string, unknown> = {},
  extra: Partial<ToolBlock> = {},
): ToolBlock {
  return {
    ...runningTool(name, input, extra),
    output: "ok",
    durationMs: 120,
  };
}

describe("resolveLiveStatus", () => {
  it("cycles through crisp localized thinking phrases when no blocks exist yet", () => {
    expect(resolveLiveStatus([], enT, 0)).toEqual({
      label: "Checking context",
      petState: "thinking",
      motionKind: "thinking",
      isGenericThinking: true,
    });
    expect(resolveLiveStatusLabel(undefined, enT, 1)).toBe("Making progress");
    expect(resolveLiveStatusLabel(undefined, enT, 2)).toBe("Planning next step");
    expect(resolveLiveStatusLabel(undefined, enT, 3)).toBe("Preparing reply");

    expect(resolveLiveStatusLabel([], deT, 0)).toBe("Prüft Anfrage"); // i18n-allow
    expect(resolveLiveStatusLabel([], deT, 1)).toBe("Kommt voran"); // i18n-allow
    expect(resolveLiveStatusLabel([], deT, 2)).toBe("Plant nächsten Schritt"); // i18n-allow
    expect(resolveLiveStatusLabel([], deT, 3)).toBe("Bereitet Antwort vor"); // i18n-allow
  });

  it("derives crisp connector and account phrases in German and English", () => {
    const connectorCases: ToolBlock[] = [
      runningTool("connected_operations", { operation: "list" }),
      runningTool("mcp__dodaios__list_connectors", {}),
      runningTool("dodaios_api", { endpoint: "/api/v1/connectors" }),
      runningTool("tool_search", { query: "gmail" }),
    ];
    for (const block of connectorCases) {
      expect(resolveLiveStatus([block], deT).label).toBe("Durchsucht Konnektoren");
      expect(resolveLiveStatus([block], enT).label).toBe("Searching connectors");
    }

    const accountCases: ToolBlock[] = [
      runningTool("search_accounts", {}),
      runningTool("connected_operations", { scope: "accounts" }),
      runningTool("dodaios_api", { endpoint: "/api/v1/accounts" }),
    ];
    for (const block of accountCases) {
      expect(resolveLiveStatus([block], deT).label).toBe("Durchsucht alle Konten");
      expect(resolveLiveStatus([block], enT).label).toBe("Searching all accounts");
    }
  });

  it("derives crisp mail, calendar, and integration service labels in German and English", () => {
    expect(resolveLiveStatus([runningTool("mcp__claude_ai_Gmail__search_messages")], deT).label).toBe(
      "Durchsucht E-Mails",
    );
    expect(resolveLiveStatus([runningTool("mcp__claude_ai_Gmail__search_messages")], enT).label).toBe(
      "Searching mail",
    );

    expect(resolveLiveStatus([runningTool("gmail__list_messages")], deT).label).toBe("Durchsucht E-Mails");
    expect(resolveLiveStatus([runningTool("gmail__get_message")], deT).label).toBe("Prüft E-Mails"); // i18n-allow
    expect(resolveLiveStatus([runningTool("gmail__get_message")], enT).label).toBe("Checking mail");

    expect(resolveLiveStatus([runningTool("gmail__send_draft")], deT).label).toBe("Schreibt E-Mail");
    expect(resolveLiveStatus([runningTool("gmail__send_draft")], enT).label).toBe("Drafting email");

    expect(resolveLiveStatus([runningTool("mcp__codex_apps__google_calendar__get_events")], deT).label).toBe(
      "Prüft Kalender", // i18n-allow
    );
    expect(resolveLiveStatus([runningTool("mcp__codex_apps__google_calendar__get_events")], enT).label).toBe(
      "Checking calendar",
    );
    expect(resolveLiveStatus([runningTool("google_calendar__create_event")], deT).label).toBe(
      "Plant Termin",
    );
    expect(resolveLiveStatus([runningTool("google_calendar__create_event")], enT).label).toBe(
      "Scheduling event",
    );

    expect(resolveLiveStatus([runningTool("mcp__notion__search_pages")], deT).label).toBe(
      "Durchsucht Notion",
    );
    expect(resolveLiveStatus([runningTool("mcp__notion__search_pages")], enT).label).toBe(
      "Searching Notion",
    );
    expect(resolveLiveStatus([runningTool("github__get_issue")], deT).label).toBe("Prüft GitHub"); // i18n-allow
    expect(resolveLiveStatus([runningTool("github__get_issue")], enT).label).toBe("Checking GitHub");
    expect(resolveLiveStatus([runningTool("slack__post_message")], deT).label).toBe("Schreibt in Slack");
    expect(resolveLiveStatus([runningTool("slack__post_message")], enT).label).toBe("Drafting in Slack");
  });

  it("derives crisp coding-agent orchestration labels in German and English", () => {
    expect(resolveLiveStatus([runningTool("job_status")], deT).label).toBe("Prüft Agenten-Status"); // i18n-allow
    expect(resolveLiveStatus([runningTool("job_status")], enT).label).toBe("Checking agent status");

    expect(resolveLiveStatus([runningTool("mcp__dodaios__agents_list")], deT).label).toBe(
      "Prüft Agenten-Status", // i18n-allow
    );
    expect(
      resolveLiveStatus([runningTool("dodaios_api", { endpoint: "/api/v1/coding-threads" })], deT).label,
    ).toBe("Prüft Agenten-Status"); // i18n-allow

    expect(resolveLiveStatus([runningTool("spawn_worker", { role: "coder" })], deT).label).toBe(
      "Startet Agenten",
    );
    expect(resolveLiveStatus([runningTool("spawn_worker", { role: "coder" })], enT).label).toBe(
      "Starting agent",
    );

    expect(resolveLiveStatus([runningTool("message_agent")], deT).label).toBe("Fragt Agenten");
    expect(resolveLiveStatus([runningTool("message_agent")], enT).label).toBe("Messaging agent");

    expect(resolveLiveStatus([runningTool("await_jobs")], deT).label).toBe("Wartet auf Agenten");
    expect(resolveLiveStatus([runningTool("await_jobs")], enT).label).toBe("Waiting for agents");
  });

  it("derives crisp web search, webpage, file, and shell command labels", () => {
    expect(resolveLiveStatus([runningTool("search_web", { query: "hyperframes docs" })], deT).label).toBe(
      "Durchsucht das Web",
    );
    expect(resolveLiveStatus([runningTool("WebSearch", { query: "release notes" })], enT).label).toBe(
      "Searching the web",
    );
    expect(
      resolveLiveStatus([runningTool("fetch_url", { url: "https://www.github.com/org/repo" })], deT).label,
    ).toBe("Prüft github.com"); // i18n-allow

    expect(resolveLiveStatus([runningTool("search_workspace", { query: "coding agent" })], enT)).toEqual({
      label: "Searching coding agent",
      petState: "searching",
      motionKind: "searching",
    });
    expect(
      resolveLiveStatus([runningTool("grep_search", { pattern: "(?:foo|bar)+\\s+" })], deT).label,
    ).toBe("Durchsucht Dateien");
    expect(
      resolveLiveStatus([runningTool("grep_search", { pattern: "(?:foo|bar)+\\s+" })], enT).label,
    ).toBe("Searching files");

    expect(
      resolveLiveStatus(
        [runningTool("read_file", { file_path: "C:/repo/src/DodaiosChatView.tsx" })],
        enT,
      ),
    ).toEqual({
      label: "Reading DodaiosChatView.tsx",
      petState: "searching",
      motionKind: "searching",
    });
    expect(
      resolveLiveStatus(
        [runningTool("read_file", { file_path: "C:/repo/src/DodaiosChatView.tsx" })],
        deT,
      ).label,
    ).toBe("Liest DodaiosChatView.tsx");

    expect(
      resolveLiveStatus([runningTool("run_command", { CommandLine: "npm test -- --run" })], deT).label,
    ).toBe("Führt Tests aus"); // i18n-allow
    expect(
      resolveLiveStatus([runningTool("run_command", { CommandLine: "npm test -- --run" })], enT).label,
    ).toBe("Running tests");
    expect(
      resolveLiveStatus([runningTool("run_command", { CommandLine: "gws gmail +triage" })], deT).label,
    ).toBe("Prüft E-Mails"); // i18n-allow
    expect(
      resolveLiveStatus([runningTool("run_command", { CommandLine: "git status --short" })], enT).label,
    ).toBe("Checking repository");
  });

  it("uses clean explicit toolSummary and subagent activity while blocking raw tool names, JSON, and IDs", () => {
    expect(
      resolveLiveStatus(
        [
          runningTool("run_command", {
            toolSummary: "Check running coding agents",
            CommandLine: "git status",
          }),
        ],
        enT,
      ),
    ).toEqual({
      label: "Check running coding agents",
      petState: "working",
      motionKind: "working",
    });

    const subagentBlock = runningTool("spawn_agent", {}, {
      subagent: {
        description: "Copying videos locally",
        agentType: "worker",
        model: "default",
        prompt: "Copy videos",
        background: false,
        threadId: "t-1",
        status: "running",
        summary: "",
        activity: "Downloading posts",
        lastTool: "",
        tokens: null,
        toolUses: 1,
        durationMs: null,
        startedMs: 1_000,
        finishedMs: null,
        blocks: [],
      },
    });
    expect(resolveLiveStatus([subagentBlock], enT)).toEqual({
      label: "Downloading posts",
      petState: "working",
      motionKind: "working",
    });

    // Adversarial inputs must NEVER leak raw tool names, JSON, or internal IDs.
    const leakyCases: TurnBlock[][] = [
      [
        runningTool("mcp__dodaios__internal_weird_tool_99", {
          raw: '{"token":123}',
          id: "9f8e7d6c-5b4a-3928-1716-151413121110",
        }),
      ],
      [runningTool("mystery_snake_tool", { toolSummary: "Calling mcp__gmail__list_messages" })],
      [runningTool("mystery_snake_tool", { toolSummary: '{"action":"scan"}' })],
      [runningTool("mystery_snake_tool", { toolSummary: "Inspect call_abc12345" })],
      [
        runningTool("run_command", {
          CommandLine: 'powershell -NoProfile -Command "$x = Get-ChildItem C:\\secret"',
        }),
      ],
      [runningTool("read_file", { file_path: "/tmp/9f8e7d6c-5b4a-3928-1716-151413121110.json" })],
      [
        {
          kind: "reasoning",
          id: "r-leak",
          text: "**Calling connected_operations for call_9f8e7d6c**",
          durationMs: null,
          live: true,
          startedMs: 1_000,
        },
      ],
    ];
    for (const blocks of leakyCases) {
      for (const t of [enT, deT]) {
        const label = resolveLiveStatus(blocks, t).label;
        expect(label).not.toMatch(/__|internal_weird_tool|mystery_snake_tool|connected_operations/);
        expect(label).not.toMatch(/[{}\[\]]/);
        expect(label).not.toMatch(/9f8e7d6c|call_abc12345|powershell/i);
      }
    }
  });

  it("transitions to calm progress phrases after completed tools and avoids getting stuck on commentary or settled text", () => {
    const afterConnectorTool: TurnBlock[] = [doneTool("connected_operations", { operation: "list" })];
    expect(resolveLiveStatus(afterConnectorTool, deT, 0).label).toBe("Kommt voran");
    expect(resolveLiveStatus(afterConnectorTool, enT, 0).label).toBe("Making progress");
    expect(resolveLiveStatus(afterConnectorTool, deT, 0).isGenericThinking).toBe(true);
    expect(resolveLiveStatusLabel(afterConnectorTool, deT, 1)).toBe("Wertet Ergebnisse aus");
    expect(resolveLiveStatusLabel(afterConnectorTool, enT, 1)).toBe("Reviewing results");

    const commentary: TurnBlock[] = [
      { kind: "text", id: "x-c", text: "Checking your connectors now.", phase: "commentary" },
    ];
    expect(resolveLiveStatus(commentary, deT, 0).label).toBe("Kommt voran");
    expect(resolveLiveStatus(commentary, enT, 0).label).toBe("Making progress");

    const streamingReply: TurnBlock[] = [
      { kind: "text", id: "x-1", text: "Here is the overview of your connectors" },
    ];
    expect(resolveLiveStatus(streamingReply, deT, 0)).toEqual({
      label: "Formuliert Antwort",
      petState: "talking",
      motionKind: "talking",
    });
    expect(resolveLiveStatus(streamingReply, enT, 0)).toEqual({
      label: "Drafting reply",
      petState: "talking",
      motionKind: "talking",
    });
    expect(resolveLiveStatus(streamingReply, deT, 0, { textSettled: true }).label).toBe("Kommt voran");
  });

  it("extracts the latest clean bold reasoning headline emitted after tools and ignores unstructured dumps", () => {
    const blocks: TurnBlock[] = [
      {
        kind: "reasoning",
        id: "r-1",
        text: "**Inspecting workspace threads**\nLooking at session state...\n**Checking coding agent flow**\nMore internal detail here.",
        durationMs: null,
        live: true,
        startedMs: 1_000,
      },
    ];
    expect(extractReasoningHeadline(blocks)).toBe("Checking coding agent flow");
    expect(resolveLiveStatus(blocks, enT)).toEqual({
      label: "Checking coding agent flow",
      petState: "thinking",
      motionKind: "thinking",
    });

    const staleHeadline: TurnBlock[] = [blocks[0], doneTool("connected_operations")];
    expect(resolveLiveStatus(staleHeadline, deT, 0).label).toBe("Kommt voran");

    const unstructured: TurnBlock[] = [
      {
        kind: "reasoning",
        id: "r-long",
        text: "First paragraph of internal chain of thought that should stay hidden.\nSecond paragraph with more internal details.",
        durationMs: null,
        live: true,
        startedMs: 1_000,
      },
    ];
    expect(resolveLiveStatus(unstructured, enT, 0)).toEqual({
      label: "Checking context",
      petState: "thinking",
      motionKind: "thinking",
      isGenericThinking: true,
    });
  });

  it("uses error animation and calm recovery copy after a failed tool call", () => {
    const failed: TurnBlock[] = [
      doneTool("run_command", {}, { output: "Permission denied", isError: true }),
    ];
    expect(resolveLiveStatus(failed, enT)).toEqual({
      label: "Trying another way",
      petState: "error",
      motionKind: "error",
    });
    expect(resolveLiveStatus(failed, deT).label).toBe("Versucht es anders");
  });
});

describe("DodaiosWorkingStatus", () => {
  it("renders the bare 48px Dodaios PetMark with shimmering label and crossfades on status updates", () => {
    vi.useFakeTimers();
    const connectorBlocks: TurnBlock[] = [runningTool("connected_operations", { operation: "list" })];
    const { rerender } = render(<DodaiosWorkingStatus blocks={connectorBlocks} />);

    const status = screen.getByTestId("dodaios-working-status");
    expect(status.getAttribute("role")).toBe("status");

    const petMark = screen.getByTestId("pet-mark");
    expect(petMark).toBeTruthy();
    expect(petMark.style.width).toBe("48px");
    expect(petMark.style.height).toBe("48px");

    const label = screen.getByTestId("dodaios-working-label");
    expect(label.textContent).toBe("Searching connectors");
    expect(label.className).toContain("dodaios-status-shimmer");
    expect(label.className).toContain("dodaios-status-enter");

    // Transitioning to post-tool progress crossfades smoothly to "Making progress".
    rerender(<DodaiosWorkingStatus blocks={[doneTool("connected_operations", { operation: "list" })]} />);
    expect(screen.getByTestId("dodaios-working-label").textContent).toBe("Making progress");
    expect(status.querySelector(".dodaios-status-exit")?.textContent).toBe("Searching connectors");

    act(() => vi.advanceTimersByTime(250));
    expect(status.querySelector(".dodaios-status-exit")).toBeNull();
  });

  it("renders localized German status phrases when the active UI language is German and transitions settled text to progress", async () => {
    await loadUiLocale("de");
    act(() => {
      useI18nStore.getState().setUi("de", { push: false });
    });

    vi.useFakeTimers();
    const { rerender } = render(
      <DodaiosWorkingStatus blocks={[runningTool("connected_operations", { operation: "list" })]} />,
    );
    expect(screen.getByTestId("dodaios-working-label").textContent).toBe("Durchsucht Konnektoren");

    rerender(<DodaiosWorkingStatus blocks={[runningTool("job_status")]} />);
    expect(screen.getByTestId("dodaios-working-label").textContent).toBe("Prüft Agenten-Status"); // i18n-allow

    rerender(
      <DodaiosWorkingStatus
        blocks={[{ kind: "text", id: "x-interim", text: "Taking a quick look now." }]}
      />,
    );
    expect(screen.getByTestId("dodaios-working-label").textContent).toBe("Formuliert Antwort");

    act(() => vi.advanceTimersByTime(3600));
    expect(screen.getByTestId("dodaios-working-label").textContent).toBe("Kommt voran");
  });

  it("preserves Waiting for agents (N) formatting when waiting on background agents", () => {
    const waiting = [
      { id: "coding-thread:1", name: "Fix Shimmer" },
      { id: "coding-thread:2", name: "Audit Connectors" },
    ];
    expect(formatWaitingForAgents(waiting)).toBe(
      "Waiting for agents (2): Fix Shimmer, Audit Connectors",
    );

    render(<DodaiosWorkingStatus waitingAgents={waiting} />);
    expect(screen.getByTestId("dodaios-working-label").textContent).toBe(
      "Waiting for agents (2): Fix Shimmer, Audit Connectors",
    );
    expect(screen.getByTestId("pet-mark")).toBeTruthy();
  });

  it("maps running tools to matching working-act cues and triggers periodic working acts", () => {
    vi.useFakeTimers();
    const readBlocks: TurnBlock[] = [
      runningTool("read_file", { file_path: "src/PetSprite.tsx" }),
    ];
    expect(resolveWorkCue(readBlocks, "searching")).toBe("reading");

    const petsState: PetsState = {
      active: "dodaios",
      pets: [
        {
          id: "dodaios",
          name: "Dodaios",
          description: "Official Dodaios pet.",
          builtin: true,
          frame_size: 48,
          sheet_url: "/api/pets/dodaios/sheet.png",
          acts_sheet_url: "/api/pets/dodaios/acts.png",
          animations: {
            idle: { row: 0, frames: 8, fps: 6, loop: true },
            working: { row: 7, frames: 8, fps: 10, loop: true },
            searching: { row: 8, frames: 8, fps: 9, loop: true },
          },
          acts: {
            work_read: { row: 7, frames: 4, fps: 8, loop: false },
            work_eureka: { row: 8, frames: 4, fps: 9, loop: false },
          },
        },
      ],
    };
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    client.setQueryData(petKeys.all, petsState);

    render(
      <QueryClientProvider client={client}>
        <DodaiosWorkingStatus blocks={readBlocks} />
      </QueryClientProvider>,
    );

    const sprite = screen.getByTestId("pet-sprite");
    expect(sprite.dataset.state).toBe("searching");
    expect(sprite.dataset.act).toBeUndefined();

    // After the cadence delay, plays the context-matched reading scroll act.
    act(() => vi.advanceTimersByTime(WORK_ACT_INTERVAL_MS));
    expect(screen.getByTestId("pet-sprite").dataset.act).toBe("work_read");
    expect(screen.getByTestId("pet-sprite-cell").style.backgroundImage).toContain(
      "/api/pets/dodaios/acts.png",
    );

    // Once the 4-frame act finishes at 8 fps (500ms), returns smoothly to the base searching loop.
    act(() => vi.advanceTimersByTime(600));
    expect(screen.getByTestId("pet-sprite").dataset.act).toBeUndefined();
    expect(screen.getByTestId("pet-sprite-cell").style.backgroundImage).toContain(
      "/api/pets/dodaios/sheet.png",
    );
  });
});
