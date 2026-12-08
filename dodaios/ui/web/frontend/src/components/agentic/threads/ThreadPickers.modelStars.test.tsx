import { cleanup, createEvent, fireEvent, render, screen, within } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { CuratedModel } from "@/lib/agentChatApi";
import type { ComposerDraft, ProviderOption } from "@/store/agentChat";

let useAgentRailPreferences: typeof import("@/components/agentchat/agentRailPreferences").useAgentRailPreferences;
let modelAccessFamily: typeof import("@/lib/modelAccess").modelAccessFamily;
let AgentModelPicker: typeof import("./ThreadPickers").AgentModelPicker;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/i18n", async (importOriginal) => ({
    ...(await importOriginal<typeof import("@/i18n")>()),
    useT: () => (key: string) => key,
  }));
  ({ useAgentRailPreferences } = await import("@/components/agentchat/agentRailPreferences"));
  ({ modelAccessFamily } = await import("@/lib/modelAccess"));
  ({ AgentModelPicker } = await import("./ThreadPickers"));
});

const originalScrollIntoViewDesc = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollIntoView");

beforeEach(() => {
  window.localStorage.clear();
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", {
    configurable: true,
    writable: true,
    value: vi.fn(),
  });
});

afterEach(() => {
  cleanup();
  useAgentRailPreferences.setState({ favoritesOnly: false, favorites: [], hidden: [] });
  window.localStorage.clear();
  if (originalScrollIntoViewDesc) Object.defineProperty(HTMLElement.prototype, "scrollIntoView", originalScrollIntoViewDesc);
  else delete (HTMLElement.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  vi.restoreAllMocks();
});
afterAll(() => {
  vi.doUnmock("@/i18n");
  vi.resetModules();
});

const model = (id: string, label: string): CuratedModel => ({ id, label, vendor: id.split("-")[0] });
const NEON = model("gemini-4-neon", "Gemini 4 Neon");
const CARBON = model("gemini-4-carbon", "Gemini 4 Carbon");
const HYDROGEN = model("gemini-4-hydrogen", "Gemini 4 Hydrogen");
const OLD_HYDROGEN = model("gemini-3-hydrogen", "Gemini 3 Hydrogen");
const OPUS = model("claude-opus-5-5", "Claude Opus 5.5");

function providersWith(models: CuratedModel[]): ProviderOption[] {
  return [
    { id: "antigravity", family: "antigravity", label: "Antigravity", cli_installed: true, connected: true, curated_models: models },
    { id: "codex", family: "openai", label: "Codex", cli_installed: true, connected: true, curated_models: [{ id: "sol", label: "Sol model" }] },
  ] as unknown as ProviderOption[];
}

function open(models = [NEON, CARBON, HYDROGEN, OLD_HYDROGEN, OPUS]) {
  const onOpen = vi.fn();
  const onPick = vi.fn();
  render(<AgentModelPicker providers={providersWith(models)} liveModels={{}} onOpen={onOpen} onPick={onPick}
    draft={{ provider: "antigravity", model: "gemini-4-neon" } as ComposerDraft} lockedProvider={null} />);
  fireEvent.click(screen.getByTestId("thread-model-picker"));
  return { onOpen, onPick };
}

const rows = () => within(screen.getByRole("listbox")).getAllByRole("option").filter((row) => row.dataset.value);
const names = () => rows().map((row) => row.querySelector("span.truncate")?.textContent);
const row = (name: string) => rows().find((entry) => entry.textContent?.includes(name))!;
const star = (name: string) => fireEvent.click(within(row(name)).getByTestId("composer-model-star"));
const rail = (id: string) => screen.getByTestId(`composer-model-rail-${id}`);

/** Drags one row onto the upper or lower half of another, as a mouse would. */
function drag(name: string, target: string, half: "upper" | "lower") {
  const types: string[] = [];
  const dataTransfer = { types, setData: (type: string) => types.push(type), getData: () => "", effectAllowed: "", dropEffect: "" };
  const onto = row(target);
  vi.spyOn(onto, "getBoundingClientRect").mockReturnValue({ top: 100, height: 40 } as DOMRect);
  const at = (kind: "dragOver" | "drop") => {
    const event = createEvent[kind](onto, { dataTransfer });
    Object.defineProperty(event, "clientY", { value: half === "upper" ? 105 : 135 });
    fireEvent(onto, event);
  };
  fireEvent.dragStart(row(name), { dataTransfer });
  at("dragOver");
  expect(screen.getByTestId("thread-model-picker-drop")).toBeDefined();
  at("drop");
  expect(screen.queryByTestId("thread-model-picker-drop")).toBeNull();
}

describe("IDE model list", () => {
  it("lists every model strongest first and asks for newer ones when it opens", () => {
    const { onOpen } = open();
    expect(names()).toEqual(["Gemini 4 Carbon", "Gemini 4 Neon", "Gemini 4 Hydrogen", "Claude Opus 5.5"]);
    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it("shows only the starred models while the star filter is on, and all of them again after", () => {
    const { onPick } = open();
    star("Carbon");
    star("Opus");
    expect(onPick).not.toHaveBeenCalled();
    fireEvent.click(rail("favorites"));
    expect(names()).toEqual(["Gemini 4 Carbon", "Claude Opus 5.5"]);
    // Codex has no star of either kind, so it is off the rail; Antigravity needs none itself.
    expect(screen.queryByTestId("composer-model-rail-codex")).toBeNull();
    fireEvent.change(screen.getByTestId("thread-model-picker-search"), { target: { value: "neon" } });
    expect(within(screen.getByRole("listbox")).queryAllByRole("option")).toHaveLength(0);
    fireEvent.change(screen.getByTestId("thread-model-picker-search"), { target: { value: "" } });
    fireEvent.click(rail("favorites"));
    expect(names()).toHaveLength(4);
  });

  it("shows all models of a starred agent that has no starred model", () => {
    useAgentRailPreferences.setState({ favoritesOnly: true, favorites: [modelAccessFamily("antigravity")] });
    open();
    expect(names()).toHaveLength(4);
  });

  it("takes a starred earlier version out of the older models", () => {
    open();
    fireEvent.click(screen.getByTestId("thread-model-picker-fold"));
    star("Gemini 3 Hydrogen");
    expect(screen.queryByTestId("thread-model-picker-fold")).toBeNull();
    expect(names()).toContain("Gemini 3 Hydrogen");
  });

  it("keeps the order rows are dragged into, and puts a new model in its ranked place", () => {
    open([NEON, HYDROGEN, OPUS]);
    drag("Opus", "Neon", "upper");
    expect(names()).toEqual(["Claude Opus 5.5", "Gemini 4 Neon", "Gemini 4 Hydrogen"]);
    drag("Neon", "Hydrogen", "lower");
    expect(names()).toEqual(["Claude Opus 5.5", "Gemini 4 Hydrogen", "Gemini 4 Neon"]);
    cleanup();
    // The next time, the CLI also lists Carbon, its new strongest model.
    open([NEON, HYDROGEN, OPUS, CARBON]);
    expect(names()).toEqual(["Gemini 4 Carbon", "Claude Opus 5.5", "Gemini 4 Hydrogen", "Gemini 4 Neon"]);
  });

  it("sorts starred models under the filter and leaves the others in place", () => {
    open();
    star("Carbon");
    star("Opus");
    fireEvent.click(rail("favorites"));
    drag("Opus", "Carbon", "upper");
    expect(names()).toEqual(["Claude Opus 5.5", "Gemini 4 Carbon"]);
    fireEvent.click(rail("favorites"));
    expect(names()).toEqual(["Claude Opus 5.5", "Gemini 4 Neon", "Gemini 4 Hydrogen", "Gemini 4 Carbon"]);
  });

  it("moves a row with Alt+Arrow and puts the ranking back from the agent's menu", () => {
    open();
    // Neon is the current pick, so it is highlighted.
    fireEvent.keyDown(screen.getByTestId("thread-model-picker-search"), { key: "ArrowUp", altKey: true });
    expect(names().slice(0, 2)).toEqual(["Gemini 4 Neon", "Gemini 4 Carbon"]);
    fireEvent.contextMenu(rail("antigravity"));
    fireEvent.click(screen.getByRole("button", { name: "agent_chat.model_order_reset" }));
    expect(names().slice(0, 2)).toEqual(["Gemini 4 Carbon", "Gemini 4 Neon"]);
  });
});
