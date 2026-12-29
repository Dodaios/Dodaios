import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AgentComposer } from "@/components/agentchat/AgentComposer";
import { AgentChatStoreProvider } from "@/components/agentchat/AgentChatStoreContext";
import { resetTypeaheadCache } from "@/components/agentchat/useComposerTypeahead";
import { EMPTY_TIMELINE } from "@/components/agentchat/reduce";
import { useAgentSessionStore as useAgentChatStore, useAgentChatStore as useJarvisChatStore } from "@/store/agentChat";
import { loadDeferredLocalePartition, useI18nStore } from "@/i18n";
import { useEventStore } from "@/store/events";
import type { AgentChatCatalog } from "@/lib/agentChatApi";

/**
 * The list over the composer after "/", "@" or "$" — the gesture every
 * coding CLI has, on the chat's own text box.
 *
 * What is under test: the list opens only for the triggers the catalog row
 * names, it shows what the backend read, the arrows and Enter pick without
 * sending, Escape dismisses for that token, and a seat with no triggers gets
 * no list at all.
 */

function catalog(typeahead?: string[]): AgentChatCatalog {
  return {
    default_cwd: "C:\\work",
    shell: "pwsh",
    providers: [
      {
        id: "claude-api",
        label: "Anthropic Claude",
        family: "claude",
        runner: "claude-cli",
        models_source: "curated",
        curated_models: [{ id: "claude-opus-5", label: "Claude Opus 5" }],
        default_model: "",
        keyless: false,
        native_resume: true,
        effort_levels: ["low", "high"],
        default_effort: "high",
        permission_modes: [{ id: "default", label: "Ask before acting", description: "" }],
        default_permission_mode: "default",
        cli_installed: true,
        ...(typeahead ? { typeahead } : {}),
      },
    ],
  };
}

function seed(cat: AgentChatCatalog, overrides: Record<string, unknown> = {}) {
  useAgentChatStore.setState({
    catalog: cat,
    connections: [{ jarvis: "claude-api", key_set: true, is_active_brain: true }],
    catalogError: null,
    backendOutdated: false,
    liveModels: {},
    sessions: [],
    activeSessionId: "s-1",
    activeSession: null,
    timeline: EMPTY_TIMELINE,
    draft: {
      provider: "claude-api",
      model: "",
      effort: "high",
      permissionMode: "default",
      buildMode: "default",
      cwd: "C:\\work",
    },
    busy: false,
    lastError: null,
    loadCatalog: async () => {},
    loadSessions: async () => {},
    loadModels: async () => {},
    ...overrides,
  });
}

function composer() {
  return render(
    <AgentChatStoreProvider store={useAgentChatStore}>
      <AgentComposer />
    </AgentChatStoreProvider>,
  );
}

function box(): HTMLElement {
  return document.querySelector('[role="textbox"][contenteditable]') as HTMLElement;
}

/** Type into the box the way a person does: the value lands, the caret sits at its end. */
function type(text: string) {
  const el = box();
  el.textContent = text;
  const range = document.createRange();
  range.selectNodeContents(el);
  range.collapse(false);
  const selection = document.getSelection();
  selection?.removeAllRanges(); selection?.addRange(range);
  fireEvent.input(el);
}

const SLASH_ITEMS = [
  { value: "commit", label: "commit", hint: "Commit the work", kind: "skill", group: "project" },
  { value: "review", label: "review", hint: "Review the diff", kind: "command", group: "project",
    argument_hint: "[<pr>|<branch>]" },
  { value: "github:issue", label: "github:issue", hint: "Open an issue", kind: "skill", group: "plugins" },
];
const FILE_ITEMS = [
  { value: "src/", label: "src/", hint: "", kind: "folder", group: "files" },
  { value: "src/app.py", label: "app.py", hint: "src", kind: "file", group: "files" },
];

describe("composer typeahead", () => {
  let fetchMock: ReturnType<typeof vi.fn>;
  let sent: string[];

  beforeEach(() => {
    resetTypeaheadCache();
    window.localStorage.clear();
    useEventStore.setState({ connected: true, wsWarming: false, assistantName: "Jarvis" });
    sent = [];
    fetchMock = vi.fn(async (url: string) => {
      const u = String(url);
      if (u.includes("/api/agent-chat/typeahead")) {
        const params = new URL(u, "http://x").searchParams;
        const trigger = params.get("trigger");
        return {
          ok: true,
          status: 200,
          json: async () => ({
            trigger,
            items: trigger === "/" ? SLASH_ITEMS : FILE_ITEMS,
            truncated: false,
          }),
        } as Response;
      }
      if (u.includes("/messages")) sent.push(u);
      return { ok: true, status: 200, json: async () => ({ turn_id: "t-1" }) } as Response;
    });
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("groups slash results without changing their order and picks with Enter without sending", async () => {
    seed(catalog(["/", "@"]));
    composer();
    type("/");

    await waitFor(() => expect(screen.getByTestId("composer-typeahead")).toBeTruthy());
    const rows = screen.getAllByTestId("composer-typeahead-item");
    expect(rows.map((r) => r.textContent)).toEqual([
      "/commitCommit the workSkill",
      "/reviewReview the diffCommand",
      "/github:issueOpen an issueSkill",
    ]);
    expect(screen.getAllByRole("group").map((group) => group.getAttribute("aria-label"))).toEqual([
      "In this folder", "Plugins",
    ]);
    expect(screen.getAllByTestId("composer-typeahead-kind").map((el) => el.textContent)).toEqual([
      "Skill",
      "Command",
      "Skill",
    ]);
    expect(rows[0].querySelector(".lucide-git-commit-horizontal")).toBeTruthy();
    expect(rows[1].querySelector(".lucide-scan-search")).toBeTruthy();
    expect(rows[2].querySelector("[data-logo], img")).toBeTruthy();
    // The first entry takes no arguments, so no usage line; the second one does.
    expect(screen.queryByTestId("composer-typeahead-usage")).toBeNull();
    fireEvent.keyDown(box(), { key: "ArrowDown" });
    const usage = screen.getByTestId("composer-typeahead-usage");
    expect(usage.textContent).toBe("/review [<pr>|<branch>]");
    expect(usage.closest(".sr-only, [hidden]")).toBeNull();
    expect(rows[1].contains(usage)).toBe(false);
    const typeaheadCall = fetchMock.mock.calls.find((c) => String(c[0]).includes("/typeahead"));
    const asked = new URL(String(typeaheadCall?.[0]), "http://x").searchParams;
    // The whole list is read once and filtered here, however long the CLI's is.
    expect(asked.get("q")).toBe("");
    expect(Number(asked.get("limit"))).toBeGreaterThanOrEqual(1000);
    // Native CLI completions belong to the IDE chat surface.
    expect(asked.get("surface")).toBe("agent");
    expect(asked.get("provider")).toBe("claude-api");
    expect(asked.get("cwd")).toBe("C:\\work");

    // Narrow, then arrow down to the second match and take it.
    type("/re");
    await waitFor(() =>
      expect(screen.getAllByTestId("composer-typeahead-item").map((r) => r.getAttribute("data-index"))).toEqual([
        "0",
      ]),
    );
    expect(screen.getByTestId("composer-typeahead-item").textContent).toContain("/review");
    fireEvent.keyDown(box(), { key: "Enter" });
    await waitFor(() => expect(box().textContent).toBe("/review "));
    expect(sent).toEqual([]);
    expect(screen.queryByTestId("composer-typeahead")).toBeNull();
  });

  it("reapplies the current search when the localized description arrives", async () => {
    seed(catalog(["/"]));
    fetchMock.mockResolvedValue({
      ok: true, status: 200, json: async () => ({ trigger: "/", truncated: false, items: [
        { value: "effort", label: "effort", hint: "Set effort", localize_hint: true, kind: "command", group: "cli" },
      ] }),
    } as Response);
    composer();
    type("/denk");
    await waitFor(() => expect(screen.getByTestId("composer-typeahead-empty").textContent).toBe("Nothing matches"));
    const locale = useI18nStore.getState().ui;
    try {
      await act(async () => {
        useI18nStore.getState().setUi("de", { push: false });
        await loadDeferredLocalePartition("ide", "de");
      });
      const option = await screen.findByTestId("composer-typeahead-item");
      expect(option.textContent).toContain("Denkaufwand");
      expect(box().textContent).toBe("/denk");
    } finally {
      act(() => useI18nStore.getState().setUi(locale, { push: false }));
    }
  });

  it("uses bundled logos for reported service commands and prefixed capabilities", async () => {
    seed(catalog(["/"]));
    fetchMock.mockResolvedValue({
      ok: true, status: 200, json: async () => ({ trigger: "/", truncated: false, items: [
        { value: "github:issue", label: "issue", hint: "", kind: "command", group: "cli" },
        { value: "plugin:gmail", label: "Mail", hint: "", kind: "capability", group: "plugins" },
        { value: "cli:gh", label: "Issues", hint: "", kind: "capability", group: "plugins" },
      ] }),
    } as Response);
    composer();
    type("/");
    const rows = await screen.findAllByTestId("composer-typeahead-item");
    expect(rows).toHaveLength(3);
    for (const row of rows) expect(row.querySelector("[data-logo], img")).toBeTruthy();
  });

  it("shows the file name first, keeps the full path and uses the explorer icon", async () => {
    seed(catalog(["/", "@"]));
    composer();
    type("see @ap");
    await waitFor(() => expect(screen.getAllByTestId("composer-typeahead-item")).toHaveLength(2));
    expect(screen.getAllByTestId("composer-typeahead-item").map((r) => r.textContent)).toEqual([
      "srcFolder",
      "app.pysrc/File",
    ]);
    const [folder, file] = screen.getAllByTestId("composer-typeahead-item");
    expect(folder.title).toBe("@src/");
    expect(file.title).toBe("@src/app.py");
    await waitFor(() => expect(file.querySelector('[data-file-icon="python"]')).toBeTruthy());
    expect(screen.getAllByTestId("composer-typeahead-kind").map((el) => el.textContent)).toEqual(["Folder", "File"]);
  });

  it("gives IDE actions their own heading and preserves a dollar pick", async () => {
    seed(catalog(["$"]));
    fetchMock.mockResolvedValue({
      ok: true, status: 200, json: async () => ({ trigger: "$", truncated: false, items: [
        { value: "ship", label: "ship", hint: "Review a pull request", kind: "command", group: "ide" },
      ] }),
    } as Response);
    composer();
    type("$sh");
    const action = await screen.findByTestId("composer-typeahead-item");
    await waitFor(() => expect(action.closest('[role="group"]')?.getAttribute("aria-label")).toBe("Dodaios actions"));
    expect(action.querySelector(".lucide-rocket")).toBeTruthy();
    expect(action.getAttribute("aria-selected")).toBe("true");
    fireEvent.click(action);
    expect(box().textContent).toBe("$ship ");
    expect(sent).toEqual([]);
  });

  it("paints a known command and a picked file in the box, and leaves a typo plain", async () => {
    class FakeHighlight {
      ranges: Range[];
      constructor(...ranges: Range[]) {
        this.ranges = ranges;
      }
    }
    const registry = new Map<string, FakeHighlight>();
    vi.stubGlobal("Highlight", FakeHighlight);
    vi.stubGlobal("CSS", { highlights: registry });
    const painted = () => (registry.get("composer-token")?.ranges ?? []).map((range) => range.toString());
    seed(catalog(["/", "@"]));
    composer();

    // Typed whole, without ever picking from the list: the name alone decides.
    type("/review the branch");
    await waitFor(() => expect(painted()).toEqual(["/review"]));
    type("/reveiw the branch");
    await waitFor(() => expect(painted()).toEqual([]));

    type("/review @ap");
    await waitFor(() => expect(screen.getAllByTestId("composer-typeahead-item")).toHaveLength(2));
    fireEvent.keyDown(box(), { key: "ArrowDown" });
    fireEvent.keyDown(box(), { key: "Enter" });
    await waitFor(() => expect(box().textContent).toBe("/review @src/app.py "));
    await waitFor(() => expect(painted()).toEqual(["/review", "@src/app.py"]));
    expect(sent).toEqual([]);
  });

  it("asks the backend per keystroke for @ and keeps a folder pick open on its contents", async () => {
    seed(catalog(["/", "@"]));
    composer();
    type("look at @sr");

    // The list opens at once ("Looking…"); the request follows the debounce.
    await waitFor(() => expect(screen.getByTestId("composer-typeahead")).toBeTruthy());
    const asked = () =>
      fetchMock.mock.calls
        .map((c) => new URL(String(c[0]), "http://x").searchParams)
        .filter((p) => p.get("trigger") === "@");
    await waitFor(() => expect(asked().at(-1)?.get("q")).toBe("sr"));
    await waitFor(() => expect(screen.getAllByTestId("composer-typeahead-item")).toHaveLength(2));

    fireEvent.keyDown(box(), { key: "ArrowDown" });
    fireEvent.keyDown(box(), { key: "ArrowUp" });
    fireEvent.keyDown(box(), { key: "Tab" });
    await waitFor(() => expect(box().textContent).toBe("look at @src/"));
    expect(sent).toEqual([]);
  });

  it("dismisses on Escape for that token only, and Enter then sends", async () => {
    seed(catalog(["/", "@"]));
    composer();
    type("/");
    await waitFor(() => expect(screen.getByTestId("composer-typeahead")).toBeTruthy());

    fireEvent.keyDown(box(), { key: "Escape" });
    expect(screen.queryByTestId("composer-typeahead")).toBeNull();
    type("/c");
    await act(async () => {
      await new Promise((r) => setTimeout(r, 30));
    });
    expect(screen.queryByTestId("composer-typeahead")).toBeNull();

    fireEvent.keyDown(box(), { key: "Enter" });
    await waitFor(() => expect(sent.length).toBe(1));
  });

  it("gives a seat with no triggers no list at all", async () => {
    seed(catalog());
    composer();
    type("/");
    await act(async () => {
      await new Promise((r) => setTimeout(r, 30));
    });
    expect(screen.queryByTestId("composer-typeahead")).toBeNull();
    expect(fetchMock.mock.calls.some((c) => String(c[0]).includes("/typeahead"))).toBe(false);
  });

  it("names agents and connected plugins after @ in the Jarvis chat, and a picked plugin becomes its chip", async () => {
    const tools = [
      { id: "plugin:gmail", label: "Gmail", description: "Read and send mail", category: "plugins", group: "plugins",
        brand: "gmail", available: true, tool_names: [], skill: "" },
      { id: "plugin:notion", label: "Notion", description: "Pages", category: "plugins", group: "plugins",
        brand: "notion", available: false, tool_names: [], skill: "" },
    ];
    fetchMock.mockImplementation(async (url: string) => {
      const u = String(url);
      if (u.includes("/api/agent-chat/typeahead")) {
        return { ok: true, status: 200, json: async () => ({ trigger: "@", truncated: false,
          items: [{ value: "Mailbox", label: "Mailbox", hint: "Gmail agent", kind: "agent", group: "teammates" }] }) } as Response;
      }
      if (u.includes("/api/agent-chat/tools")) {
        return { ok: true, status: 200, json: async () => ({ items: tools, mode: "browse", total: tools.length }) } as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as Response;
    });
    seedJarvis(catalog(["@"]));
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <AgentChatStoreProvider store={useJarvisChatStore}>
          <AgentComposer />
        </AgentChatStoreProvider>
      </QueryClientProvider>,
    );
    type("ask @");

    await waitFor(() => expect(screen.getAllByTestId("composer-typeahead-item")).toHaveLength(8));
    const rows = screen.getAllByTestId("composer-typeahead-item").map((r) => r.textContent);
    // The agent first, then the six node types, then the connected plugin;
    // the disconnected one waits for a search.
    expect(rows[0]).toContain("@Mailbox");
    // An agent wears its face, not a generic robot glyph.
    expect(screen.getAllByTestId("composer-typeahead-item")[0].querySelector("svg.lucide-bot")).toBeNull();
    const names = ["Docs", "Slides", "Sheets", "Analytics", "Whiteboard", "Clips"];
    rows.slice(1, 7).forEach((row, index) => expect(row?.startsWith(`Dodaios ${names[index]}`)).toBe(true));
    expect(rows[7]).toContain("Gmail");
    expect(screen.getByTestId("composer-typeahead").textContent).toContain("Agents");
    const asked = fetchMock.mock.calls.map((c) => String(c[0]));
    expect(asked.some((u) => u.includes("/api/agent-chat/typeahead") && u.includes("surface=jarvis"))).toBe(true);

    fireEvent.click(screen.getAllByTestId("composer-typeahead-item")[7]);
    await waitFor(() => expect(box().querySelector('[data-tool-chip][data-tool-id="plugin:gmail"]')).toBeTruthy());
  });

  it("sets a node type's chip from @ in the Jarvis chat and drops the typed word", async () => {
    fetchMock.mockImplementation(async (url: string) => {
      const u = String(url);
      if (u.includes("/api/agent-chat/typeahead")) {
        return { ok: true, status: 200, json: async () => ({ trigger: "@", truncated: false, items: [] }) } as Response;
      }
      if (u.includes("/api/agent-chat/tools")) {
        return { ok: true, status: 200, json: async () => ({ items: [], mode: "browse", total: 0 }) } as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as Response;
    });
    seedJarvis(catalog(["@"]));
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <AgentChatStoreProvider store={useJarvisChatStore}>
          <AgentComposer />
        </AgentChatStoreProvider>
      </QueryClientProvider>,
    );
    type("@slid");

    await waitFor(() => expect(screen.getAllByTestId("composer-typeahead-item")).toHaveLength(1));
    fireEvent.click(screen.getAllByTestId("composer-typeahead-item")[0]);
    await waitFor(() => expect(screen.getByTestId("node-request-chip").textContent).toBe("Dodaios Slides"));
    expect(box().textContent).toBe("");
    expect(box().getAttribute("data-placeholder")).toBe("What should this presentation be about?");
  });

  it("prefetches / and @ on idle so subsequent keystrokes open synchronously without Looking...", async () => {
    seed(catalog(["/", "@"]));
    composer();
    // Wait for idle prefetch (180ms) to populate module-level caches.
    await waitFor(
      () => {
        const triggers = fetchMock.mock.calls
          .filter((c) => String(c[0]).includes("/api/agent-chat/typeahead"))
          .map((c) => new URL(String(c[0]), "http://x").searchParams.get("trigger"));
        expect(triggers).toContain("/");
        expect(triggers).toContain("@");
      },
      { timeout: 1000 },
    );
    const callsBeforeType = fetchMock.mock.calls.length;

    // Typing "@" now renders items synchronously without any "Looking…" placeholder or new fetch.
    type("@");
    expect(screen.queryByTestId("composer-typeahead-empty")).toBeNull();
    expect(screen.getAllByTestId("composer-typeahead-item").map((r) => r.textContent)).toEqual([
      "srcFolder",
      "app.pysrc/File",
    ]);
    expect(fetchMock.mock.calls.length).toBe(callsBeforeType);

    // Typing "@app" filters locally in RAM (truncated: false) with zero extra requests.
    type("@app");
    expect(screen.getAllByTestId("composer-typeahead-item").map((r) => r.textContent)).toEqual([
      "app.pysrc/File",
    ]);
    expect(fetchMock.mock.calls.length).toBe(callsBeforeType);

    // Typing "/" also renders synchronously from the prefetched cache.
    type("/");
    expect(screen.queryByTestId("composer-typeahead-empty")).toBeNull();
    expect(screen.getAllByTestId("composer-typeahead-item")).toHaveLength(3);
    expect(fetchMock.mock.calls.length).toBe(callsBeforeType);
  });
});

function seedJarvis(cat: AgentChatCatalog) {
  useJarvisChatStore.setState({
    catalog: cat,
    connections: [{ jarvis: "claude-api", key_set: true, is_active_brain: true }],
    catalogError: null,
    backendOutdated: false,
    liveModels: {},
    sessions: [],
    activeSessionId: "s-1",
    activeSession: null,
    timeline: EMPTY_TIMELINE,
    draft: { provider: "claude-api", model: "", effort: "high", permissionMode: "default", buildMode: "default", cwd: "C:\work" },
    busy: false,
    lastError: null,
    loadCatalog: async () => {},
    loadSessions: async () => {},
    loadModels: async () => {},
  } as never);
}
