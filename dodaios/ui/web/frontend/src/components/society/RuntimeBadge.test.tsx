import { cleanup, render, screen } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, describe, expect, test, vi } from "vitest";

let RuntimeBadge: typeof import("./RuntimeBadge").RuntimeBadge;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/i18n", () => ({ useT: () => (key: string) => (key === "society.runtime.runs_on" ? "Runs on {0}" : key) }));
  ({ RuntimeBadge } = await import("./RuntimeBadge"));
});

afterAll(() => {
  vi.doUnmock("@/i18n");
  vi.resetModules();
});

afterEach(cleanup);

describe("RuntimeBadge", () => {
  test.each(["hermes", "openclaw"] as const)("names the %s runtime with its logo", (runtime) => {
    render(<RuntimeBadge runtime={runtime} />);
    const badge = screen.getByRole("img", { name: `Runs on society.runtime.${runtime}` });
    expect(badge.querySelector(`[data-testid="provider-logo-${runtime}"]`)).toBeTruthy();
  });

  test("an agent without a runtime runs on Jarvis", () => {
    render(<RuntimeBadge runtime={undefined} />);
    expect(screen.getByTestId("runtime-badge-jarvis")).toBeTruthy();
    expect(screen.getByTestId("runtime-mark-jarvis")).toBeTruthy();
  });
});
