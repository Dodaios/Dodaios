import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, expect, test, vi } from "vitest";
import en from "@/i18n/locales/society/en.json";

let TriggerBuilder: typeof import("../TriggerBuilder").TriggerBuilder;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/i18n", () => ({
    useLocaleChunk: () => true,
    useUiLanguage: () => "en",
    useI18nStore: { getState: () => ({ ui: "en" }) },
    useT: () => (key: string) => key.split(".").reduce<unknown>((value, part) => (value as Record<string, unknown>)?.[part], en) as string ?? key,
  }));
  ({ TriggerBuilder } = await import("../TriggerBuilder"));
});

afterAll(() => {
  vi.doUnmock("@/i18n");
  vi.resetModules();
});

afterEach(cleanup);

test("the trigger editor reads the schedule back as a sentence while typing", () => {
  render(<QueryClientProvider client={new QueryClient()}>
    <TriggerBuilder timeOnly initialValue={{ type: "cron", expression: "0 9 * * 1", timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }} onChange={() => {}} />
  </QueryClientProvider>);
  expect(screen.getByTestId("trigger-preview").textContent).toMatch(/^Weekly on Monday at 09:00/);
  fireEvent.change(screen.getByDisplayValue("0 9 * * 1"), { target: { value: "*/15 * * * *" } });
  expect(screen.getByTestId("trigger-preview").textContent).toBe("Every 15 minutes");
});
