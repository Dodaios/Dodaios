import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/embeddedDesktop", () => ({ hasEmbeddedDesktopBridge: vi.fn(() => false) }));
vi.mock("@/lib/openExternal", async (load) => {
  const actual = await load<typeof import("@/lib/openExternal")>();
  return {
    ...actual,
    openExternalUrl: vi.fn(async () => true),
  };
});

import { hasEmbeddedDesktopBridge } from "@/lib/embeddedDesktop";
import { openExternalUrl } from "@/lib/openExternal";
import { openExternalTabNow, reserveExternalTab } from "@/lib/openExternalTab";

function makePopup() {
  return {
    closed: false,
    opener: window as Window | null,
    close: vi.fn(function (this: { closed: boolean }) {
      this.closed = true;
    }),
    focus: vi.fn(),
    location: { href: "about:blank", replace: vi.fn() },
  };
}

beforeEach(() => {
  vi.mocked(hasEmbeddedDesktopBridge).mockReturnValue(false);
  vi.mocked(openExternalUrl).mockReset().mockResolvedValue(true);
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("reserveExternalTab", () => {
  it("opens a blank tab synchronously in a browser, severs opener, and navigates it", async () => {
    const child = makePopup();
    const openSpy = vi.spyOn(window, "open").mockReturnValue(child as unknown as Window);

    const tab = reserveExternalTab();
    expect(openSpy).toHaveBeenCalledWith("about:blank", "_blank");
    expect(child.opener).toBeNull();

    await expect(tab.open("https://github.com/login/device")).resolves.toBe(true);
    expect(child.location.replace).toHaveBeenCalledWith("https://github.com/login/device");
    expect(child.focus).toHaveBeenCalledTimes(1);
    expect(openExternalUrl).not.toHaveBeenCalled();

    // Cancelling after navigation must leave the navigated tab open.
    tab.cancel();
    expect(child.close).not.toHaveBeenCalled();
  });

  it("skips window.open inside an embedded desktop shell and uses openExternalUrl", async () => {
    vi.mocked(hasEmbeddedDesktopBridge).mockReturnValue(true);
    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);

    const tab = reserveExternalTab();
    expect(openSpy).not.toHaveBeenCalled();

    await expect(tab.open("https://github.com/login/device")).resolves.toBe(true);
    expect(openExternalUrl).toHaveBeenCalledWith("https://github.com/login/device");
  });

  it("closes the reserved blank tab when cancelled before navigation", () => {
    const child = makePopup();
    vi.spyOn(window, "open").mockReturnValue(child as unknown as Window);

    const tab = reserveExternalTab();
    tab.cancel();
    expect(child.close).toHaveBeenCalledTimes(1);
  });

  it("closes the reserved tab and refuses unsafe, mailto, or credential-bearing URLs", async () => {
    for (const bad of [
      "javascript:alert(1)",
      "file:///etc/passwd",
      "mailto:user@example.com",
      "https://user:pass@example.test/",
    ]) {
      const child = makePopup();
      vi.spyOn(window, "open").mockReturnValue(child as unknown as Window);

      const tab = reserveExternalTab();
      await expect(tab.open(bad)).resolves.toBe(false);
      expect(child.close).toHaveBeenCalledTimes(1);
      expect(child.location.replace).not.toHaveBeenCalled();
      expect(openExternalUrl).not.toHaveBeenCalled();
    }
  });

  it("rejects non-HTTP(S) URLs even inside an embedded desktop shell", async () => {
    vi.mocked(hasEmbeddedDesktopBridge).mockReturnValue(true);
    const tab = reserveExternalTab();
    await expect(tab.open("mailto:user@example.com")).resolves.toBe(false);
    expect(openExternalUrl).not.toHaveBeenCalled();
  });

  it("falls back to openExternalUrl when synchronous window.open is blocked", async () => {
    vi.spyOn(window, "open").mockReturnValue(null);

    const tab = reserveExternalTab();
    await expect(tab.open("https://mcp.notion.com/authorize")).resolves.toBe(true);
    expect(openExternalUrl).toHaveBeenCalledWith("https://mcp.notion.com/authorize");
  });

  it("closes the tab and falls back if opener isolation is refused", async () => {
    const child = makePopup();
    Object.defineProperty(child, "opener", { get: () => window, set: () => undefined });
    vi.spyOn(window, "open").mockReturnValue(child as unknown as Window);

    const tab = reserveExternalTab();
    expect(child.close).toHaveBeenCalledTimes(1);

    await expect(tab.open("https://github.com/login/device")).resolves.toBe(true);
    expect(child.location.replace).not.toHaveBeenCalled();
    expect(openExternalUrl).toHaveBeenCalledWith("https://github.com/login/device");
  });

  it("falls back to openExternalUrl if the user closed the reserved tab before the URL arrived", async () => {
    const child = makePopup();
    vi.spyOn(window, "open").mockReturnValue(child as unknown as Window);

    const tab = reserveExternalTab();
    child.closed = true;

    await expect(tab.open("https://github.com/login/device")).resolves.toBe(true);
    expect(child.location.replace).not.toHaveBeenCalled();
    expect(openExternalUrl).toHaveBeenCalledWith("https://github.com/login/device");
  });

  it("does not overwrite or close a reserved tab the user navigated elsewhere", async () => {
    const child = makePopup();
    Object.defineProperty(child.location, "href", {
      get: () => {
        throw new Error("SecurityError");
      },
    });
    vi.spyOn(window, "open").mockReturnValue(child as unknown as Window);

    const tab = reserveExternalTab();
    await expect(tab.open("https://github.com/login/device")).resolves.toBe(true);
    expect(child.location.replace).not.toHaveBeenCalled();
    expect(child.close).not.toHaveBeenCalled();
    expect(openExternalUrl).toHaveBeenCalledWith("https://github.com/login/device");
  });

  it("keeps the navigated tab open if focus() throws", async () => {
    const child = makePopup();
    child.focus.mockImplementation(() => {
      throw new Error("focus denied");
    });
    vi.spyOn(window, "open").mockReturnValue(child as unknown as Window);

    const tab = reserveExternalTab();
    await expect(tab.open("https://github.com/login/device")).resolves.toBe(true);
    expect(child.location.replace).toHaveBeenCalledWith("https://github.com/login/device");
    expect(child.close).not.toHaveBeenCalled();
    expect(openExternalUrl).not.toHaveBeenCalled();
  });
});

describe("openExternalTabNow", () => {
  it("rejects invalid URLs without opening a blank tab", async () => {
    const openSpy = vi.spyOn(window, "open").mockReturnValue(makePopup() as unknown as Window);
    await expect(openExternalTabNow("javascript:alert(1)")).resolves.toBe(false);
    expect(openSpy).not.toHaveBeenCalled();
    expect(openExternalUrl).not.toHaveBeenCalled();
  });

  it("opens a valid URL synchronously in a browser without double-opening", async () => {
    const child = makePopup();
    const openSpy = vi.spyOn(window, "open").mockReturnValue(child as unknown as Window);

    await expect(openExternalTabNow("https://t.me/BotFather")).resolves.toBe(true);
    expect(openSpy).toHaveBeenCalledWith("about:blank", "_blank");
    expect(child.opener).toBeNull();
    expect(child.location.replace).toHaveBeenCalledWith("https://t.me/BotFather");
    expect(openExternalUrl).not.toHaveBeenCalled();
  });
});
