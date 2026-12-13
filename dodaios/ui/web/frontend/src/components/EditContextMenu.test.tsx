import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import { EditContextMenu, wantsNativeTextMenu } from "@/components/EditContextMenu";
import { captureEditSnapshot } from "@/lib/editActions";
import { resetFileLaunchersForTests } from "@/lib/openLocalPath";

type Host = { __JARVIS_EMBEDDED_DESKTOP?: boolean; __DODAIOS_NATIVE_TEXT_MENU?: boolean };
const host = window as unknown as Host;

afterEach(() => {
  cleanup();
  resetFileLaunchersForTests();
  vi.restoreAllMocks();
  delete host.__JARVIS_EMBEDDED_DESKTOP;
  delete host.__DODAIOS_NATIVE_TEXT_MENU;
  document.body.innerHTML = "";
});

function field(): HTMLTextAreaElement {
  const area = document.createElement("textarea");
  area.value = "Hallo Welt";
  document.body.appendChild(area);
  return area;
}

describe("wantsNativeTextMenu", () => {
  it("leaves a text field to the native menu when the shell enabled it", () => {
    host.__JARVIS_EMBEDDED_DESKTOP = true;
    host.__DODAIOS_NATIVE_TEXT_MENU = true;
    expect(wantsNativeTextMenu(captureEditSnapshot(field()))).toBe(true);
  });

  it("keeps the app menu in the desktop window without the shell flag", () => {
    host.__JARVIS_EMBEDDED_DESKTOP = true;
    expect(wantsNativeTextMenu(captureEditSnapshot(field()))).toBe(false);
  });

  it("keeps the app menu on plain chrome with nothing selected", () => {
    host.__DODAIOS_NATIVE_TEXT_MENU = true;
    const div = document.createElement("div");
    document.body.appendChild(div);
    expect(wantsNativeTextMenu(captureEditSnapshot(div))).toBe(false);
  });

  it("keeps the app menu in a terminal", () => {
    host.__DODAIOS_NATIVE_TEXT_MENU = true;
    const term = document.createElement("div");
    term.setAttribute("data-jarvis-terminal", "");
    Object.assign(term, {
      __jarvisTerminalBridge: { getSelection: () => "ls", paste: () => {}, focus: () => {} },
    });
    document.body.appendChild(term);
    expect(wantsNativeTextMenu(captureEditSnapshot(term))).toBe(false);
  });
});

describe("EditContextMenu", () => {
  it("does not open over a text field and lets the native menu through", () => {
    host.__JARVIS_EMBEDDED_DESKTOP = true;
    host.__DODAIOS_NATIVE_TEXT_MENU = true;
    render(<EditContextMenu />);
    const area = field();
    const notCancelled = fireEvent.contextMenu(area, { clientX: 10, clientY: 10 });
    expect(notCancelled).toBe(true);
    expect(screen.queryByRole("menu")).toBeNull();
  });
});

describe("EditContextMenu area entries", () => {
  it("shows the clicked area's own entries and runs them", async () => {
    const { attachContextActions } = await import("@/lib/contextActions");
    render(<EditContextMenu />);
    const area = document.createElement("div");
    const inner = document.createElement("span");
    area.appendChild(inner);
    document.body.appendChild(area);
    const ran: string[] = [];
    attachContextActions(area, () => [
      { id: "clear", label: "Clear terminal", run: () => void ran.push("clear") },
    ]);
    const notCancelled = fireEvent.contextMenu(inner, { clientX: 5, clientY: 5 });
    expect(notCancelled).toBe(false);
    fireEvent.click(screen.getByRole("menuitem", { name: /Clear terminal/ }));
    await Promise.resolve();
    expect(ran).toEqual(["clear"]);
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("offers Open link and Copy link address on a link", () => {
    render(<EditContextMenu />);
    const link = document.createElement("a");
    link.href = "https://example.com/page";
    link.textContent = "page";
    document.body.appendChild(link);
    fireEvent.contextMenu(link, { clientX: 5, clientY: 5 });
    expect(screen.getByRole("menuitem", { name: /Open link|edit_menu.open_link/ })).toBeTruthy();
    expect(screen.getByRole("menuitem", { name: /Copy link address|edit_menu.copy_link/ })).toBeTruthy();
  });

  it("enables Select all in a terminal that can select its buffer", () => {
    render(<EditContextMenu />);
    const term = document.createElement("div");
    term.setAttribute("data-jarvis-terminal", "");
    let selected = false;
    Object.assign(term, {
      __jarvisTerminalBridge: {
        getSelection: () => "",
        paste: () => {},
        focus: () => {},
        selectAll: () => {
          selected = true;
        },
      },
    });
    document.body.appendChild(term);
    fireEvent.contextMenu(term, { clientX: 5, clientY: 5 });
    const item = screen.getByRole("menuitem", { name: /Select all|edit_menu.select_all/ });
    expect((item as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(item);
    expect(selected).toBe(true);
  });

  it("stays out when a component already claimed the click", () => {
    render(<EditContextMenu />);
    const term = document.createElement("div");
    term.setAttribute("data-jarvis-terminal", "");
    Object.assign(term, {
      __jarvisTerminalBridge: { getSelection: () => "", paste: () => {}, focus: () => {} },
    });
    term.addEventListener("contextmenu", (e) => e.preventDefault());
    document.body.appendChild(term);
    fireEvent.contextMenu(term, { clientX: 5, clientY: 5 });
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("offers editor launchers, reveal, and Copy path on a local file link instead of Open link", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/settings/file-launchers") {
        return new Response(
          JSON.stringify({
            file_manager: true,
            editors: [
              { id: "code", label: "VS Code", installed: true },
              { id: "cursor", label: "Cursor", installed: false },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ opened: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    render(<EditContextMenu />);
    const wrapper = document.createElement("div");
    wrapper.setAttribute("data-file-cwd", "C:\\Repo");
    const link = document.createElement("a");
    link.setAttribute("href", "#jarvis-local=src%2FApp.tsx");
    link.setAttribute("data-file-path", "src/App.tsx");
    link.setAttribute("data-open-in-editor", "");
    link.textContent = "App.tsx";
    const clicked = vi.fn((e: MouseEvent) => e.preventDefault());
    link.addEventListener("click", clicked);
    wrapper.appendChild(link);
    document.body.appendChild(wrapper);

    fireEvent.contextMenu(link, { clientX: 12, clientY: 12 });

    expect(screen.queryByRole("menuitem", { name: /Open link|edit_menu.open_link/ })).toBeNull();
    expect(screen.queryByRole("menuitem", { name: /Copy link address|edit_menu.copy_link/ })).toBeNull();

    const vscodeItem = await screen.findByRole("menuitem", { name: /VS Code/ });
    const cursorItem = screen.getByRole("menuitem", { name: /Cursor/ });
    expect((vscodeItem as HTMLButtonElement).disabled).toBe(false);
    expect((cursorItem as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByRole("menuitem", { name: /Open in Editor|edit_menu.open_in_editor/ })).toBeTruthy();
    expect(screen.getByRole("menuitem", { name: /Copy path|edit_menu.copy_path/ })).toBeTruthy();

    fireEvent.click(vscodeItem);
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/settings/open-path",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ path: "src/App.tsx", cwd: "C:\\Repo", opener: "code" }),
        }),
      );
    });

    fireEvent.contextMenu(link, { clientX: 12, clientY: 12 });
    fireEvent.click(screen.getByRole("menuitem", { name: /Open in Editor|edit_menu.open_in_editor/ }));
    await waitFor(() => {
      expect(clicked).toHaveBeenCalledTimes(1);
    });
  });
});
