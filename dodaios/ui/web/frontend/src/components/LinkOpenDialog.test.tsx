import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const external = vi.hoisted(() => ({ open: vi.fn(async (_url: string) => true) }));
vi.mock("@/lib/openExternal", () => ({ openExternalUrl: external.open }));

import {
  openLink,
  useIdeBrowserLinkStore,
  useLinkChoiceStore,
} from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { useEventStore } from "@/store/events";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { usePullRequestPanelStore } from "@/store/idePullRequest";
import { AppSettingsGroup } from "@/views/settings/AppSettingsGroup";
import { LinkOpenDialog } from "./LinkOpenDialog";

vi.mock("@/hooks/useTheme", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useTheme")>()),
  useTheme: () => ({ theme: "dark" as const, preference: "dark" as const, setPreference: vi.fn(), toggle: vi.fn() }),
}));

const URL_ = "https://github.com/example/app/issues/7";

/** The app mounts the dialog while a link waits for the choice. */
function Host() {
  const asking = useLinkChoiceStore((state) => state.asking !== null);
  return asking ? <LinkOpenDialog /> : null;
}

function desktop(name?: string) {
  vi.stubGlobal("dodaiosDesktop", {
    shell: "electron",
    openExternal: vi.fn(),
    ...(name === undefined ? {} : { defaultBrowserName: async () => name }),
  });
}

beforeEach(() => {
  localStorage.clear();
  external.open.mockClear();
  useLinkChoiceStore.setState({ preference: "ask", asking: null });
  useIdeBrowserLinkStore.setState({ pending: null });
  useEventStore.setState({ activeSection: "agentic-ide" });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("where a clicked link opens", () => {
  it("in a browser tab it opens in that browser without asking", async () => {
    await expect(openLink(URL_)).resolves.toBe(true);
    expect(external.open).toHaveBeenCalledWith(URL_);
    expect(useLinkChoiceStore.getState().asking).toBeNull();
  });

  it("in the desktop window it asks, names the default browser, and opens beside the chat", async () => {
    desktop("Google Chrome");
    render(<Host />);
    let opened: Promise<boolean> = Promise.resolve(false);
    await act(async () => { opened = openLink(URL_); });
    expect(await screen.findByText("Where should links open?")).toBeTruthy();
    expect(screen.getByTestId("link-open-address").textContent).toBe("github.com/example/app/issues/7");
    expect(await screen.findByText("Open in Google Chrome")).toBeTruthy();

    fireEvent.click(screen.getByTestId("link-open-confirm"));
    await expect(opened).resolves.toBe(true);
    expect(useIdeBrowserLinkStore.getState().pending?.url).toBe(URL_);
    expect(useIdeSidePanelStore.getState().tabs).toContain("browser");
    expect(external.open).not.toHaveBeenCalled();
    expect(screen.queryByTestId("link-open-dialog")).toBeNull();
    // Not remembered: the next link asks again.
    await act(async () => { void openLink(URL_); });
    expect(screen.getByTestId("link-open-dialog")).toBeTruthy();
  });

  it("remembers the browser when asked to, and stops asking", async () => {
    desktop();
    render(<Host />);
    await act(async () => { void openLink(URL_); });
    expect(screen.getByText("Open in your browser")).toBeTruthy();
    fireEvent.click(screen.getByTestId("link-open-browser"));
    fireEvent.click(screen.getByTestId("link-open-remember"));
    fireEvent.click(screen.getByTestId("link-open-confirm"));
    await waitFor(() => expect(external.open).toHaveBeenCalledWith(URL_));
    expect(localStorage.getItem("dodaios.links.openIn")).toBe("browser");

    await act(async () => { await openLink("https://example.com/"); });
    expect(external.open).toHaveBeenLastCalledWith("https://example.com/");
    expect(screen.queryByTestId("link-open-dialog")).toBeNull();
  });

  it("opens nothing when the choice is cancelled, and that is no failure", async () => {
    desktop();
    render(<Host />);
    let opened: Promise<boolean> = Promise.resolve(false);
    await act(async () => { opened = openLink(URL_); });
    fireEvent.click(screen.getByText("Cancel"));
    await expect(opened).resolves.toBe(true);
    expect(external.open).not.toHaveBeenCalled();
    expect(useIdeBrowserLinkStore.getState().pending).toBeNull();
    expect(screen.queryByTestId("link-open-dialog")).toBeNull();
  });

  it("a link clicked on another page brings the chat forward with the browser beside it", async () => {
    desktop();
    useLinkChoiceStore.setState({ preference: "app" });
    useEventStore.setState({ activeSection: "settings" });
    await act(async () => { await openLink(URL_); });
    expect(useEventStore.getState().activeSection).toBe("agentic-ide");
    expect(useIdeBrowserLinkStore.getState().pending?.url).toBe(URL_);
  });

  it("a pull request opens in the side panel's Pull request tab without asking", async () => {
    desktop();
    useEventStore.setState({ activeSection: "settings" });
    await act(async () => { await openLink("https://github.com/example/app/pull/7/files"); });
    expect(useLinkChoiceStore.getState().asking).toBeNull();
    expect(external.open).not.toHaveBeenCalled();
    expect(usePullRequestPanelStore.getState().current).toEqual({ repo: "example/app", number: 7 });
    expect(useIdeSidePanelStore.getState().active).toBe("pull-request");
    expect(useIdeSidePanelStore.getState().open).toBe(true);
    expect(useEventStore.getState().activeSection).toBe("agentic-ide");
  });

  it("anything but a web address leaves the app as before", async () => {
    desktop();
    await act(async () => { await openLink("mailto:someone@example.com"); });
    expect(external.open).toHaveBeenCalledWith("mailto:someone@example.com");
    expect(useLinkChoiceStore.getState().asking).toBeNull();
  });
});

describe("the setting", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ supported: false }))));
  });

  it("only the desktop window offers it", () => {
    render(<AppSettingsGroup />);
    expect(screen.queryByText("Open links")).toBeNull();
  });

  it("brings the question back after a remembered choice", () => {
    desktop();
    useLinkChoiceStore.getState().setPreference("browser");
    render(<AppSettingsGroup />);
    expect(screen.getByText("Open links")).toBeTruthy();
    fireEvent.click(within(screen.getByRole("radiogroup", { name: "Open links" })).getByRole("radio", { name: "Ask" }));
    expect(useLinkChoiceStore.getState().preference).toBe("ask");
    expect(localStorage.getItem("dodaios.links.openIn")).toBe("ask");
  });
});
