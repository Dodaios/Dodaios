import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SettingsView } from "@/views/SettingsView";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows only the fixed word and applies activation without a download", async () => {
  const request = vi.fn(async (_url: string, init?: RequestInit) => ({
    ok: true,
    json: async () => init?.method === "POST"
      ? { ok: true, persisted: true, applied_live: true }
      : { phrase: "Dodaios", engine: "dodaios", enabled: false, wake_available: true },
  }));
  vi.stubGlobal("fetch", request);
  render(<SettingsView sections={["wake-word"]} />);
  const toggle = await screen.findByRole("switch", { name: /Dodaios/ });
  await waitFor(() => expect(toggle.hasAttribute("disabled")).toBe(false));
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.queryByRole("combobox")).toBeNull();
  fireEvent.click(toggle);
  await waitFor(() => expect(request).toHaveBeenCalledWith(
    "/api/settings/wake-word/activation",
    expect.objectContaining({ method: "POST", body: JSON.stringify({ enabled: true }) }),
  ));
  expect(request.mock.calls.some(([url]) => url.includes("download"))).toBe(false);
});

it("keeps activation off when the packaged model fails verification", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => ({
    ok: true,
    json: async () => ({ phrase: "Dodaios", enabled: false, wake_available: false }),
  })));
  render(<SettingsView sections={["wake-word"]} />);
  expect((await screen.findByRole("alert")).textContent).toContain("Dodaios");
  expect(screen.getByRole("switch").hasAttribute("disabled")).toBe(true);
});
