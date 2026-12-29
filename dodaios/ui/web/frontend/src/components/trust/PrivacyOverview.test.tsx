import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import { loadLocaleChunk } from "@/i18n";
import type { ProviderInUse } from "@/lib/trustApi";
import { PrivacyOverview } from "./PrivacyOverview";

const ALL_LOCAL = "Everything runs on this computer.";

beforeAll(async () => {
  await loadLocaleChunk("trust");
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

async function leavesSection(providers: ProviderInUse[]): Promise<string> {
  const body = {
    accounts: [], providers, cloud: providers.filter((p) => !p.local), channels: [], screen_context: false, known_recipients: 0,
    memory: { available: false, count: 0, learning_paused: false, paused_until: null },
  };
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } })));
  render(<PrivacyOverview />);
  return (await screen.findByTestId("privacy-leaves")).textContent ?? "";
}

const local = { role: "stt", provider: "faster-whisper", label: "Whisper", local: true };

it("promises that everything stays here only when every role was read and is local", async () => {
  expect(await leavesSection([local])).toContain(ALL_LOCAL);
  cleanup();
  expect(await leavesSection([])).not.toContain(ALL_LOCAL);
  cleanup();
  const spare = { role: "stt", provider: "groq-api", label: "Groq", local: false };
  const shown = await leavesSection([local, spare]);
  expect(shown).toContain("Groq");
  expect(shown).not.toContain(ALL_LOCAL);
});
