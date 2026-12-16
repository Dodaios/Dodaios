import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useI18nStore } from "@/i18n";
import CanopyWindow from "./CanopyWindow";

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
  useI18nStore.getState().setUi("de", { push: false });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  useI18nStore.getState().setUi("en", { push: false });
});

it("renders a full window and preserves the verified player across a refocus", async () => {
  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ app: "dodaios-canopy", installed: true, version: "0.5.4" }));
  const { rerender } = render(<CanopyWindow />);
  const frame = await screen.findByTitle("Canopy");
  expect(screen.getByTestId("canopy-window").contains(frame)).toBe(true);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(frame.getAttribute("src")).toBe("http://127.0.0.1:7820/?lang=de");
  expect(frame.getAttribute("sandbox")).not.toMatch(/allow-(popups|top-navigation)/);
  rerender(<CanopyWindow />);
  expect(screen.getByTitle("Canopy")).toBe(frame);
  expect(fetch).toHaveBeenCalledOnce();
});

it("offers an explicit same-window handoff on an unrecognized local browser port", async () => {
  vi.mocked(fetch).mockRejectedValueOnce(new TypeError("Unavailable"));
  const open = vi.spyOn(window, "open");
  render(<CanopyWindow />);
  const handoff = await screen.findByRole("link");
  expect(handoff.getAttribute("target")).toBe("_self");
  expect(handoff.getAttribute("referrerpolicy")).toBe("no-referrer");
  expect(handoff.getAttribute("href")).toBe("http://127.0.0.1:7820/?lang=de");
  expect(open).not.toHaveBeenCalled();
  expect(document.querySelector("iframe")).toBeNull();
});

it("does not offer an unverified player when a different application answers", async () => {
  vi.mocked(fetch).mockResolvedValueOnce(Response.json({ app: "other", installed: true, version: "0.5.4" }));
  render(<CanopyWindow />);
  await screen.findByRole("status");
  await screen.findByRole("button");
  expect(document.querySelector("iframe")).toBeNull();
  expect(screen.queryByRole("link")).toBeNull();
});
