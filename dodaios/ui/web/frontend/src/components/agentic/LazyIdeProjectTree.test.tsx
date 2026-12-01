import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { LazyIdeProjectTree } from "./LazyIdeProjectTree";
import { useEventStore } from "@/store/events";
import { useIdeThreadsStore } from "@/store/ideThreads";

const load = vi.hoisted(() => {
  let release!: () => void;
  const ready = new Promise<void>((resolve) => { release = resolve; });
  return { modules: 0, broken: false, ready, release };
});
vi.mock("@/i18n", () => ({ useT: () => (key: string) => key, translate: (key: string) => key }));
vi.mock("./threads/ThreadTree", async () => {
  load.modules += 1;
  await load.ready;
  return { ThreadTree: () => {
    if (load.broken) throw new Error("List render failed");
    return <input aria-label="List filter" />;
  } };
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("defers the list's code, keeps its instance through every page and layout, and contains a failed list", async () => {
  expect(load.modules).toBe(0);
  const view = render(<LazyIdeProjectTree />);
  expect(screen.getByRole("status").getAttribute("aria-busy")).toBe("true");
  await act(async () => load.release());
  const filter = await screen.findByLabelText("List filter");
  expect(load.modules).toBe(1);
  fireEvent.change(filter, { target: { value: "Current project" } });
  // The one list: neither the page on screen nor the coding view's layout swaps it for another.
  for (const layout of ["grid", "threads"] as const) {
    for (const activeSection of ["chats", "agentic-ide", "visualization"] as const) {
      act(() => { useIdeThreadsStore.setState({ layout }); useEventStore.setState({ activeSection }); });
      view.rerender(<LazyIdeProjectTree />);
      expect(screen.getByLabelText("List filter")).toBe(filter);
    }
  }
  expect((filter as HTMLInputElement).value).toBe("Current project");

  vi.spyOn(console, "error").mockImplementation(() => undefined);
  act(() => useEventStore.setState({ activeSection: "agentic-ide" }));
  load.broken = true;
  view.rerender(<LazyIdeProjectTree />);
  fireEvent.click(await screen.findByRole("button", { name: "view_error_boundary.back_to_chats" }));
  await waitFor(() => expect(useEventStore.getState().activeSection).toBe("chats"));
});
