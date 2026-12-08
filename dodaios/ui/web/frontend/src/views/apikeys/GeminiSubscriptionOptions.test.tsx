import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";
import type { GeminiCallOptions } from "./GeminiSubscriptionOptions";

let GeminiSubscriptionOptions: typeof import("./GeminiSubscriptionOptions").GeminiSubscriptionOptions;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/i18n", () => ({ useT: () => (key: string) => key }));
  ({ GeminiSubscriptionOptions } = await import("./GeminiSubscriptionOptions"));
});

afterAll(() => {
  vi.doUnmock("@/i18n");
  vi.resetModules();
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const MODELS = [
  { id: "quick-low", label: "Quick (Low)", family: "Quick", effort: "low" },
  { id: "quick-high", label: "Quick (High)", family: "Quick", effort: "high" },
  { id: "deep-xhigh", label: "Deep (XHigh)", family: "Deep", effort: "xhigh" },
  { id: "deep-high", label: "Deep (High)", family: "Deep", effort: "high" },
  { id: "deep-medium", label: "Deep (Medium)", family: "Deep", effort: "medium" },
  { id: "planner", label: "Planner (Deep)", family: "Planner (Deep)", effort: "" },
];
const SAVED: GeminiCallOptions = {
  voice: "", interruptions: false, speed: 1, thinking_model: "", instructions: "",
};

/** A backend that keeps what was saved, like the real one. */
function backend(start: Partial<GeminiCallOptions> = {}, status = 200) {
  let options = { ...SAVED, ...start };
  const saves: GeminiCallOptions[] = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    if (path.endsWith("/models")) return { ok: true, status: 200, json: async () => ({ models: MODELS }) };
    if (init?.method === "PUT") {
      options = JSON.parse(String(init.body)) as GeminiCallOptions;
      saves.push(options);
    }
    return {
      ok: status === 200,
      status,
      json: async () => ({
        options, voices: ["Fola", "Arlo"], speed_range: [0.5, 3], default_thinking_model: "quick-low",
      }),
    };
  }));
  return saves;
}

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><GeminiSubscriptionOptions /></QueryClientProvider>);
}

const pick = async (label: string, option: RegExp | string) => {
  fireEvent.click(await screen.findByRole("combobox", { name: label }));
  fireEvent.click(await screen.findByRole("option", { name: option }));
};

it("offers the same rows as the other live card and saves a chosen voice at once", async () => {
  const saves = backend();
  show();
  await pick("live.voice", "Arlo");
  await waitFor(() => expect(saves).toEqual([{ ...SAVED, voice: "Arlo" }]));
  expect(await screen.findByText("live.saved")).toBeTruthy();
  for (const row of ["google_live.interruptions", "google_live.speed", "live.thinking_model",
    "live.reasoning", "providers_page.instructions_row"]) expect(screen.getByText(row)).toBeTruthy();
  // The live model is Google's choice on a subscription, and the card says so.
  expect(screen.getByText("google_live.live_model_fixed")).toBeTruthy();
});

it("starts a chosen thinking model on its lightest effort and lets the person raise it", async () => {
  const saves = backend();
  show();
  await pick("live.thinking_model", "Deep");
  await waitFor(() => expect(saves.at(-1)?.thinking_model).toBe("deep-medium"));
  // Listed from the quickest to the most thorough, in Google's own spelling.
  fireEvent.click(await screen.findByRole("combobox", { name: "live.reasoning" }));
  expect((await screen.findAllByRole("option")).map((option) => option.textContent))
    .toEqual(["Medium", "High", "XHigh"]);
  fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
  await pick("live.reasoning", "High");
  await waitFor(() => expect(saves.at(-1)?.thinking_model).toBe("deep-high"));
  // Another model keeps the effort when it offers the same one.
  await pick("live.thinking_model", "Quick");
  await waitFor(() => expect(saves.at(-1)?.thinking_model).toBe("quick-high"));
  await pick("live.thinking_model", /google_live.thinking_fastest/);
  await waitFor(() => expect(saves.at(-1)?.thinking_model).toBe(""));
});

it("keeps a saved model the account no longer lists on show", async () => {
  backend({ thinking_model: "retired-model" });
  show();
  const model = await screen.findByRole("combobox", { name: "live.thinking_model" });
  await waitFor(() => expect(model.textContent).toContain("retired-model"));
});

it("saves talking over the answer and the person's own rules", async () => {
  const saves = backend();
  show();
  fireEvent.click(await screen.findByRole("switch", { name: "google_live.interruptions" }));
  await waitFor(() => expect(saves.at(-1)?.interruptions).toBe(true));
  fireEvent.click(screen.getByTestId("gemini-live-instructions-toggle"));
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "Keep it short." } });
  fireEvent.click(screen.getByRole("button", { name: "live.save_changes" }));
  await waitFor(() => expect(saves.at(-1)).toEqual({ ...SAVED, interruptions: true, instructions: "Keep it short." }));
  await waitFor(() => expect(screen.queryByRole("button", { name: "live.save_changes" })).toBeNull());
});

it("shows nothing on a backend from before these options", async () => {
  backend({}, 404);
  show();
  await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalled());
  expect(screen.queryByTestId("gemini-subscription-options")).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});
