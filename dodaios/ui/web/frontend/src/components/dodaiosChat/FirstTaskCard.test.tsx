import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { IdeProject } from "@/lib/agenticIdeApi";
import { loadDeferredLocalePartition } from "@/i18n";
import { useEventStore } from "@/store/events";
import { useFirstSeatStore } from "@/store/firstSeat";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { FirstTaskCard } from "./FirstTaskCard";

beforeEach(async () => {
  await loadDeferredLocalePartition("misc", "en");
  vi.stubGlobal("fetch", vi.fn(async () => new Response("{}")));
  useEventStore.getState().setActiveSection("chats");
  useFirstSeatStore.setState({ state: "ready", label: "Codex" });
  useIdeProjectsStore.setState({ projects: [], loaded: true, action: null });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  useFirstSeatStore.setState({ state: null, label: "" });
  useIdeProjectsStore.setState({ projects: [], loaded: false, action: null });
});

it("opens the sample project in the coding threads with one click", () => {
  render(<FirstTaskCard />);
  expect(screen.getByTestId("first-task-card").textContent).toContain("Try your first coding task");
  fireEvent.click(screen.getByTestId("first-task-open"));
  expect(useIdeProjectsStore.getState().action?.kind).toBe("open-playground");
  expect(useEventStore.getState().activeSection).toBe("agentic-ide");
  expect(useIdeThreadsStore.getState().layout).toBe("threads");
});

it("stays away while nothing can answer, and once there is a project", () => {
  useFirstSeatStore.setState({ state: "missing" });
  const view = render(<FirstTaskCard />);
  expect(view.container.innerHTML).toBe("");
  useFirstSeatStore.setState({ state: "ready" });
  useIdeProjectsStore.setState({ projects: [{ id: "p" } as IdeProject] });
  view.rerender(<FirstTaskCard />);
  expect(view.container.innerHTML).toBe("");
  // Not read yet is not the same as none.
  useIdeProjectsStore.setState({ projects: [], loaded: false });
  view.rerender(<FirstTaskCard />);
  expect(view.container.innerHTML).toBe("");
});
