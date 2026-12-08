import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";

let release!: () => void;
const ready = new Promise<void>((resolve) => { release = resolve; });
const load = { modules: 0, broken: false, ready, release };

let LazyIdeProjectTree: typeof import("./LazyIdeProjectTree").LazyIdeProjectTree;
let useEventStore: typeof import("@/store/events").useEventStore;
let useIdeThreadsStore: typeof import("@/store/ideThreads").useIdeThreadsStore;

beforeAll(async () => {
  vi.resetModules();
  vi.doMock("@/i18n", async (importOriginal) => ({
    ...(await importOriginal<typeof import("@/i18n")>()),
    useT: () => (key: string) => key,
    translate: (key: string) => key,
  }));
  vi.doMock("./threads/ThreadTree", async () => {
    load.modules += 1;
    await load.ready;
    return { ThreadTree: () => {
      if (load.broken) throw new Error("List render failed");
      return <input aria-label="List filter" />;
    } };
  });

  ({ LazyIdeProjectTree } = await import("./LazyIdeProjectTree"));
  ({ useEventStore } = await import("@/store/events"));
  ({ useIdeThreadsStore } = await import("@/store/ideThreads"));
});

afterEach(() => { cleanup(); vi.restoreAllMocks(); });
afterAll(() => {
  vi.doUnmock("@/i18n");
  vi.doUnmock("./threads/ThreadTree");
  vi.resetModules();
});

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
