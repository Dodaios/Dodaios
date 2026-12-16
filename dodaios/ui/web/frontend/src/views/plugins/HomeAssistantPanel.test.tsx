import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { HomeAssistantPanel } from "./HomeAssistantPanel";

vi.mock("@/i18n", () => ({ translate: (key: string) => key }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("does not query while disconnected and loads entities only on request", async () => {
  const fetcher = vi.fn(async (_input: RequestInfo | URL) => new Response(JSON.stringify({
    success: true,
    entities: [{ entity_id: "light.desk", state: "on", friendly_name: "Desk" }],
    total: 1,
    returned: 1,
  })));
  vi.stubGlobal("fetch", fetcher);

  const { rerender } = render(<HomeAssistantPanel connected={false} />);
  expect(fetcher).not.toHaveBeenCalled();
  expect((screen.getByRole("button", { name: "plugins_view.home_panel.load" }) as HTMLButtonElement).disabled).toBe(true);

  rerender(<HomeAssistantPanel connected />);
  expect(fetcher).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "plugins_view.home_panel.load" }));

  await screen.findByText("Desk");
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(String(fetcher.mock.calls[0][0])).toContain("/api/marketplace/plugins/home_assistant/entities?offset=0");
  expect(screen.getByText("plugins_view.home_panel.read_only_note")).toBeDefined();
});

it("rejects invalid domain filters without making a request", () => {
  const fetcher = vi.fn();
  vi.stubGlobal("fetch", fetcher);
  render(<HomeAssistantPanel connected />);
  fireEvent.change(screen.getByLabelText("plugins_view.home_panel.domain"), {
    target: { value: "light/door" },
  });
  fireEvent.click(screen.getByRole("button", { name: "plugins_view.home_panel.load" }));

  expect(screen.getByRole("alert").textContent).toBe("plugins_view.home_panel.invalid_domain");
  expect(fetcher).not.toHaveBeenCalled();
});

it("loads the next entity page only when requested", async () => {
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(String(input), "http://localhost");
    const offset = Number(url.searchParams.get("offset"));
    const entities = offset === 0
      ? Array.from({ length: 60 }, (_, index) => ({
          entity_id: `sensor.item_${index}`,
          state: "ready",
        }))
      : [{ entity_id: "sensor.item_60", state: "ready" }];
    return new Response(JSON.stringify({
      success: true,
      entities,
      total: 61,
      returned: entities.length,
    }));
  });
  vi.stubGlobal("fetch", fetcher);
  render(<HomeAssistantPanel connected />);

  fireEvent.click(screen.getByRole("button", { name: "plugins_view.home_panel.load" }));
  await screen.findByText("sensor.item_0", { selector: "span" });
  fireEvent.click(screen.getByRole("button", { name: "plugins_view.home_panel.next" }));
  await screen.findByText("sensor.item_60", { selector: "span" });

  expect(fetcher).toHaveBeenCalledTimes(2);
  expect(String(fetcher.mock.calls[1][0])).toContain("offset=60");
});
