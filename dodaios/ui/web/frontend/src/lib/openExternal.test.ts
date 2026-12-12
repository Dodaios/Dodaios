import { afterEach, describe, expect, it, vi } from "vitest";

import { openExternalUrl } from "@/lib/openExternal";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("openExternalUrl", () => {
  it("uses the Electron desktop bridge first when available", async () => {
    const openExternal = vi.fn(async () => ({ ok: true }));
    vi.stubGlobal("dodaiosDesktop", {
      shell: "electron",
      startFileDrag: vi.fn(),
      windowCommand: vi.fn(),
      setZoom: vi.fn(),
      openExternal,
    });
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock as unknown as typeof fetch);
    const winOpen = vi.spyOn(window, "open").mockImplementation(() => null);

    await expect(openExternalUrl("https://github.com/")).resolves.toBe(true);
    expect(openExternal).toHaveBeenCalledWith("https://github.com/");
    expect(fetchMock).not.toHaveBeenCalled();
    expect(winOpen).not.toHaveBeenCalled();
  });

  it("falls back to the backend bridge when Electron openExternal fails or rejects", async () => {
    const openExternal = vi.fn().mockRejectedValueOnce(new Error("no handler"));
    vi.stubGlobal("dodaiosDesktop", {
      shell: "electron",
      startFileDrag: vi.fn(),
      windowCommand: vi.fn(),
      setZoom: vi.fn(),
      openExternal,
    });
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({ opened: true }),
    }));
    vi.stubGlobal("fetch", fetchMock as unknown as typeof fetch);

    await expect(openExternalUrl("https://github.com/")).resolves.toBe(true);
    expect(openExternal).toHaveBeenCalledWith("https://github.com/");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("reports true when the backend bridge opens the browser", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({
        ok: true,
        json: async () => ({ opened: true }),
      })) as unknown as typeof fetch,
    );
    const winOpen = vi.spyOn(window, "open").mockImplementation(() => null);
    await expect(openExternalUrl("https://example.test/auth")).resolves.toBe(true);
    expect(winOpen).not.toHaveBeenCalled();
  });

  it("falls back to a tab and reports whether one was created", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({
        ok: true,
        json: async () => ({ opened: false }),
      })) as unknown as typeof fetch,
    );
    const winOpen = vi
      .spyOn(window, "open")
      .mockImplementation(() => ({}) as unknown as Window);
    await expect(openExternalUrl("https://example.test/auth")).resolves.toBe(true);
    expect(winOpen).toHaveBeenCalledWith(
      "https://example.test/auth",
      "_blank",
      "noopener,noreferrer",
    );
  });

  it("reports false when the bridge misses and the popup blocker eats the tab", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({
        ok: true,
        json: async () => ({ opened: false }),
      })) as unknown as typeof fetch,
    );
    vi.spyOn(window, "open").mockImplementation(() => null);
    await expect(openExternalUrl("https://example.test/auth")).resolves.toBe(false);
  });

  it("never hands the fallback tab anything but a web or mail address", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({
        ok: true,
        json: async () => ({ opened: false }),
      })) as unknown as typeof fetch,
    );
    const winOpen = vi
      .spyOn(window, "open")
      .mockImplementation(() => ({}) as unknown as Window);
    for (const url of [
      "javascript:alert(1)",
      "JaVaScRiPt:alert(1)",
      " javascript:alert(1)",
      "data:text/html,<script>1</script>",
      "file:///C:/Windows/win.ini",
      "ms-msdt:/id",
      "//example.test/no-scheme",
      "https://name@example.test/",
      "https://",
    ]) {
      await expect(openExternalUrl(url)).resolves.toBe(false);
    }
    expect(winOpen).not.toHaveBeenCalled();
    await expect(openExternalUrl("mailto:someone@example.test")).resolves.toBe(true);
    expect(winOpen).toHaveBeenCalledTimes(1);
  });
});

it("rejects malformed or credential-bearing addresses before calling a bridge", async () => {
  const fetchMock = vi.fn();
  const openExternal = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("dodaiosDesktop", {
    shell: "electron", startFileDrag: vi.fn(), windowCommand: vi.fn(), setZoom: vi.fn(), openExternal,
  });
  for (const raw of ["https://user@example.test/", "https://", "data:text/plain,hello"]) {
    await expect(openExternalUrl(raw)).resolves.toBe(false);
  }
  expect(fetchMock).not.toHaveBeenCalled();
  expect(openExternal).not.toHaveBeenCalled();
});
