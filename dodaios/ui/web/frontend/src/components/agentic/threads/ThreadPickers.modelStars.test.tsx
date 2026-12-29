import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useAgentRailPreferences } from "@/components/agentchat/agentRailPreferences";
import type { CuratedModel } from "@/lib/agentChatApi";
import { modelAccessFamily } from "@/lib/modelAccess";
import { noteOfferedModels } from "@/lib/modelPreferences";
import type { ComposerDraft, ProviderOption } from "@/store/agentChat";
import { AgentModelPicker } from "./ThreadPickers";

vi.mock("@/i18n", () => ({ useT: () => (key: string) => key }));

/** jsdom has no PointerEvent; without it a fired pointer event loses its coordinates and button. */
class PointerEventStub extends MouseEvent {
  pointerId: number;
  constructor(type: string, init: PointerEventInit = {}) { super(type, init); this.pointerId = init.pointerId ?? 1; }
}

beforeEach(() => {
  vi.stubGlobal("PointerEvent", PointerEventStub);
  window.localStorage.clear();
  HTMLElement.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  useAgentRailPreferences.setState({ favoritesOnly: false, favorites: [], hidden: [] });
  window.localStorage.clear();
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
const names = () => rows().map((row) => row.querySelector("span.break-words")?.textContent);
const row = (name: string) => rows().find((entry) => entry.textContent?.includes(name))!;
const star = (name: string) => fireEvent.click(within(row(name)).getByTestId("composer-model-star"));
const rail = (id: string) => screen.getByTestId(`composer-model-rail-${id}`);

const LEFT = 0;
const RIGHT = 2;

/** Holds `item` and moves the pointer onto `target`, both 40 px tall in one column. */
function hold(item: HTMLElement, target: HTMLElement, button = LEFT) {
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    const top = Array.from(this.parentElement?.children ?? []).indexOf(this) * 40;
    return { top, bottom: top + 40, height: 40, left: 0, right: 300, width: 300 } as DOMRect;
  });
  const middle = (element: HTMLElement) => element.getBoundingClientRect().top + 20;
  const buttons = button === RIGHT ? 2 : 1;
  fireEvent.pointerDown(item, { button, buttons, clientY: middle(item) });
  fireEvent.pointerMove(item, { button: -1, buttons, clientY: middle(target) });
}

/** Lets go: a left release also clicks, a right one asks for the menu. */
function letGo(item: HTMLElement, button = LEFT) {
  fireEvent.pointerUp(item, { button, buttons: 0 });
  if (button === RIGHT) fireEvent.contextMenu(item);
  else fireEvent.click(item);
}

function drag(item: HTMLElement, target: HTMLElement, button = LEFT) {
  hold(item, target, button);
  letGo(item, button);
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

  it("shows a newly released model while the star filter is on", () => {
    noteOfferedModels("antigravity", "agy-cli", [NEON, HYDROGEN]);
    open([NEON, HYDROGEN]);
    star("Neon");
    fireEvent.click(rail("favorites"));
    expect(names()).toEqual(["Gemini 4 Neon"]);
    cleanup();
    const released = [CARBON, NEON, HYDROGEN];
    noteOfferedModels("antigravity", "agy-cli", released);
    open(released);
    expect(names()).toEqual(["Gemini 4 Carbon", "Gemini 4 Neon"]);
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
    drag(row("Opus"), row("Neon"));
    expect(names()).toEqual(["Claude Opus 5.5", "Gemini 4 Neon", "Gemini 4 Hydrogen"]);
    drag(row("Neon"), row("Hydrogen"));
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
    drag(row("Opus"), row("Carbon"));
    expect(names()).toEqual(["Claude Opus 5.5", "Gemini 4 Carbon"]);
    fireEvent.click(rail("favorites"));
    expect(names()).toEqual(["Claude Opus 5.5", "Gemini 4 Neon", "Gemini 4 Hydrogen", "Gemini 4 Carbon"]);
  });

  it("drags with the right button too, without picking a model or opening a menu", () => {
    const { onPick } = open([NEON, HYDROGEN, OPUS]);
    const menu = vi.fn();
    document.addEventListener("contextmenu", menu);
    drag(row("Neon"), row("Hydrogen"), RIGHT);
    expect(names()).toEqual(["Gemini 4 Hydrogen", "Gemini 4 Neon", "Claude Opus 5.5"]);
    drag(row("Neon"), row("Hydrogen"));
    expect(names()).toEqual(["Gemini 4 Neon", "Gemini 4 Hydrogen", "Claude Opus 5.5"]);
    document.removeEventListener("contextmenu", menu);
    expect(menu).not.toHaveBeenCalled();
    expect(onPick).not.toHaveBeenCalled();
  });

  it("puts the held row back on Escape and keeps the list open", () => {
    open([NEON, HYDROGEN, OPUS]);
    const held = row("Neon");
    hold(held, row("Opus"), RIGHT);
    expect(held.style.transform).toBe("translateY(80px)");
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(held.style.transform).toBe("");
    letGo(held, RIGHT);
    expect(names()).toEqual(["Gemini 4 Neon", "Gemini 4 Hydrogen", "Claude Opus 5.5"]);
  });

  it("reorders the agents, also while the star filter hides some", () => {
    const agents = () => within(screen.getByTestId("composer-model-rail")).getAllByRole("button")
      .map((mark) => mark.dataset.sortId).filter(Boolean);
    const providers = [...providersWith([NEON]), { id: "kimi", family: "kimi", label: "Kimi", cli_installed: true, connected: true, curated_models: [{ id: "k3", label: "K3" }] }] as ProviderOption[];
    useAgentRailPreferences.setState({ favoritesOnly: true, favorites: [modelAccessFamily("antigravity"), modelAccessFamily("kimi")] });
    render(<AgentModelPicker providers={providers} liveModels={{}} onPick={vi.fn()}
      draft={{ provider: "antigravity", model: "gemini-4-neon" } as ComposerDraft} lockedProvider={null} />);
    fireEvent.click(screen.getByTestId("thread-model-picker"));
    expect(agents()).toEqual(["antigravity", "kimi"]);
    drag(rail("kimi"), rail("antigravity"), RIGHT);
    expect(agents()).toEqual(["kimi", "antigravity"]);
    fireEvent.click(rail("favorites"));
    expect(agents()).toEqual(["kimi", "codex", "antigravity"]);
  });

  it("opens an agent's menu on the release where the system asks for it on the press", () => {
    open();
    const mark = rail("antigravity");
    const menu = () => screen.queryByRole("group", { name: "Antigravity" });
    fireEvent.pointerDown(mark, { button: RIGHT, buttons: 2 });
    fireEvent.contextMenu(mark, { button: RIGHT });
    expect(menu()).toBeNull();
    fireEvent.pointerUp(mark, { button: RIGHT, buttons: 0 });
    expect(menu()).not.toBeNull();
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
