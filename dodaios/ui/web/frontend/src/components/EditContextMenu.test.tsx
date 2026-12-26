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

  it("runs Open, VS Code, Cursor, Show in Explorer, Copy path and Select all for a nested file link", async () => {
    const resolvedPath = "C:\\Repo\\.github\\workflows\\release-cut.yml";
    const openCalls: Array<Record<string, unknown>> = [];
    const copiedTexts: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/api/settings/file-launchers") {
        return new Response(
          JSON.stringify({
            file_manager: true,
            editors: [
              { id: "code", label: "VS Code", installed: true },
              { id: "cursor", label: "Cursor", installed: true },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url === "/api/settings/resolve-path") {
        return new Response(
          JSON.stringify({ path: resolvedPath, can_open_default: true, is_dir: false }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url === "/api/settings/open-path") {
        openCalls.push(JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>);
        return new Response(JSON.stringify({ opened: true }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url === "/api/clipboard/text") {
        const body = JSON.parse(String(init?.body ?? "{}")) as { text?: string };
        if (body.text) copiedTexts.push(body.text);
        return new Response(JSON.stringify({ copied: true }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response("{}", { status: 404 });
    });

    render(<EditContextMenu />);
    const sidebar = document.createElement("aside");
    sidebar.textContent = "Sidebar chrome";
    document.body.appendChild(sidebar);

    const wrapper = document.createElement("div");
    wrapper.setAttribute("data-file-cwd", "C:\\Repo");
    const conversation = document.createElement("div");
    conversation.setAttribute("data-select-all", "");
    conversation.setAttribute("data-file-folders", JSON.stringify(["C:\\Repo\\.github\\workflows"]));
    const link = document.createElement("a");
    link.setAttribute("href", "#jarvis-local=release-cut.yml");
    link.setAttribute("data-file-path", "release-cut.yml");
    link.setAttribute("data-open-in-editor", "");
    link.textContent = "release-cut.yml";
    conversation.appendChild(link);
    wrapper.appendChild(conversation);
    document.body.appendChild(wrapper);

    // 1. Show in Explorer
    fireEvent.contextMenu(link, { clientX: 12, clientY: 12 });
    const revealItem = await screen.findByRole("menuitem", { name: /Show in |ide_projects\.show_in/ });
    fireEvent.click(revealItem);
    await waitFor(() => {
      expect(openCalls).toContainEqual(expect.objectContaining({
        path: resolvedPath,
        cwd: "C:\\Repo",
        folders: ["C:\\Repo\\.github\\workflows"],
        opener: "reveal",
      }));
    });

    // 2. Open (OS default)
    fireEvent.contextMenu(link, { clientX: 12, clientY: 12 });
    fireEvent.click(await screen.findByRole("menuitem", { name: /^(Open|edit_menu\.open_file)$/ }));
    await waitFor(() => {
      expect(openCalls).toContainEqual({
        path: resolvedPath,
        cwd: "C:\\Repo",
        folders: ["C:\\Repo\\.github\\workflows"],
      });
    });

    // 3. Open in VS Code & Open in Cursor
    fireEvent.contextMenu(link, { clientX: 12, clientY: 12 });
    fireEvent.click(await screen.findByRole("menuitem", { name: /VS Code/ }));
    await waitFor(() => {
      expect(openCalls).toContainEqual(expect.objectContaining({ path: resolvedPath, opener: "code" }));
    });

    fireEvent.contextMenu(link, { clientX: 12, clientY: 12 });
    fireEvent.click(await screen.findByRole("menuitem", { name: /Cursor/ }));
    await waitFor(() => {
      expect(openCalls).toContainEqual(expect.objectContaining({ path: resolvedPath, opener: "cursor" }));
    });

    // 4. Copy path copies the resolved nested path, not C:\Repo\release-cut.yml
    fireEvent.contextMenu(link, { clientX: 12, clientY: 12 });
    fireEvent.click(await screen.findByRole("menuitem", { name: /Copy path|edit_menu\.copy_path/ }));
    await waitFor(() => {
      expect(copiedTexts).toEqual([resolvedPath]);
    });

    // 5. Cut/Copy/Paste are disabled on a read-only file link, Select all is enabled and scoped
    fireEvent.contextMenu(link, { clientX: 12, clientY: 12 });
    expect((screen.getByRole("menuitem", { name: /Cut|edit_menu\.cut/ }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("menuitem", { name: /^Copy\s+Ctrl\+C|edit_menu\.copy\s+Ctrl\+C/ }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("menuitem", { name: /Paste|edit_menu\.paste/ }) as HTMLButtonElement).disabled).toBe(true);
    const selectAllItem = screen.getByRole("menuitem", { name: /Select all|edit_menu\.select_all/ }) as HTMLButtonElement;
    expect(selectAllItem.disabled).toBe(false);
    fireEvent.click(selectAllItem);
    await waitFor(() => {
      expect(window.getSelection()?.toString()).toBe("release-cut.yml");
    });
  });

  it("hides OS-default Open on refused script/program files while keeping editors and Explorer", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/settings/file-launchers") {
        return new Response(
          JSON.stringify({
            file_manager: true,
            editors: [{ id: "code", label: "VS Code", installed: true }],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url === "/api/settings/resolve-path") {
        return new Response(
          JSON.stringify({ path: "C:\\Repo\\scripts\\run.py", can_open_default: false, is_dir: false }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ opened: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    render(<EditContextMenu />);
    const link = document.createElement("a");
    link.setAttribute("data-file-path", "run.py");
    link.setAttribute("data-open-in-editor", "");
    document.body.appendChild(link);

    fireEvent.contextMenu(link, { clientX: 10, clientY: 10 });
    await screen.findByRole("menuitem", { name: /Show in |ide_projects\.show_in/ });
    await waitFor(() => {
      expect(screen.queryByRole("menuitem", { name: /^(Open|edit_menu\.open_file)$/ })).toBeNull();
    });
    expect(screen.getByRole("menuitem", { name: /Open in Editor|edit_menu\.open_in_editor/ })).toBeTruthy();
    expect(screen.getByRole("menuitem", { name: /VS Code/ })).toBeTruthy();
    expect(screen.getByRole("menuitem", { name: /Copy path|edit_menu\.copy_path/ })).toBeTruthy();
  });

  it("retries loading file launchers if an earlier request failed transiently", async () => {
    let attempts = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/api/settings/file-launchers") {
        attempts += 1;
        if (attempts === 1) return new Response("booting", { status: 503 });
        return new Response(
          JSON.stringify({
            file_manager: true,
            editors: [{ id: "code", label: "VS Code", installed: true }],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", { status: 404 });
    });

    render(<EditContextMenu />);
    const link = document.createElement("a");
    link.setAttribute("data-file-path", "notes.md");
    document.body.appendChild(link);

    fireEvent.contextMenu(link, { clientX: 10, clientY: 10 });
    await waitFor(() => expect(attempts).toBe(1));
    fireEvent.keyDown(window, { key: "Escape" });

    fireEvent.contextMenu(link, { clientX: 10, clientY: 10 });
    expect(await screen.findByRole("menuitem", { name: /Show in |ide_projects\.show_in/ })).toBeTruthy();
    expect(screen.getByRole("menuitem", { name: /VS Code/ })).toBeTruthy();
  });

  it("runs Cut, Copy, Paste and Select all on an editable text field", async () => {
    let clipboardText = "initial";
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/api/clipboard/text" && init?.method === "POST") {
        clipboardText = (JSON.parse(String(init.body)) as { text: string }).text;
        return new Response(JSON.stringify({ copied: true }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url === "/api/clipboard/text" && init?.method === "GET") {
        return new Response(JSON.stringify({ text: clipboardText }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response("{}", { status: 404 });
    });

    host.__JARVIS_EMBEDDED_DESKTOP = true;
    render(<EditContextMenu />);
    const area = field();
    area.setSelectionRange(0, 5); // "Hallo"

    // Copy
    fireEvent.contextMenu(area, { clientX: 10, clientY: 10 });
    fireEvent.click(screen.getByRole("menuitem", { name: /^Copy\b|edit_menu\.copy/ }));
    await waitFor(() => expect(clipboardText).toBe("Hallo"));
    expect(area.value).toBe("Hallo Welt");

    // Cut
    area.setSelectionRange(0, 6); // "Hallo "
    fireEvent.contextMenu(area, { clientX: 10, clientY: 10 });
    fireEvent.click(screen.getByRole("menuitem", { name: /Cut|edit_menu\.cut/ }));
    await waitFor(() => expect(area.value).toBe("Welt"));
    expect(clipboardText).toBe("Hallo ");

    // Paste
    area.setSelectionRange(0, 0);
    fireEvent.contextMenu(area, { clientX: 10, clientY: 10 });
    fireEvent.click(screen.getByRole("menuitem", { name: /Paste|edit_menu\.paste/ }));
    await waitFor(() => expect(area.value).toBe("Hallo Welt"));

    // Select all
    area.setSelectionRange(0, 0);
    fireEvent.contextMenu(area, { clientX: 10, clientY: 10 });
    fireEvent.click(screen.getByRole("menuitem", { name: /Select all|edit_menu\.select_all/ }));
    expect(area.selectionStart).toBe(0);
    expect(area.selectionEnd).toBe("Hallo Welt".length);
  });
});
