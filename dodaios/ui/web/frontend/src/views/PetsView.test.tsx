import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PetsView } from "@/views/PetsView";
import { useEventStore } from "@/store/events";

const IDLE = { row: 0, frames: 4, fps: 4, loop: true };

function dodaiosPet() {
  return {
    id: "dodaios",
    name: "Dodaios",
    description: "The official Dodaios pet.",
    builtin: true,
    frame_size: 48,
    animations: { idle: IDLE },
    sheet_url: "/api/pets/dodaios/sheet.png",
  };
}

function stubSinglePetServer() {
  const state = {
    active: "dodaios",
    active_id: "dodaios",
    pets: [dodaiosPet()],
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: unknown) => {
      const url = String(input);
      if (url === "/api/pets") {
        return { ok: true, status: 200, json: async () => state };
      }
      return { ok: false, status: 404, json: async () => ({}) };
    }),
  );
}

function renderView() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <PetsView />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  useEventStore.setState({ toasts: [], assistantName: "Dodaios" });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("PetsView (single official Dodaios pet)", () => {
  it("shows only the official Dodaios pet with no gallery, create, or delete controls", async () => {
    stubSinglePetServer();
    renderView();

    const card = await screen.findByTestId("pets-active-card");
    expect(await within(card).findByText("Dodaios")).toBeTruthy();
    expect(screen.queryByTestId("pets-grid")).toBeNull();
    expect(screen.queryByTestId("pet-tile-miso")).toBeNull();
    expect(screen.queryByTestId("pet-create-button")).toBeNull();
  });

  it("offers nothing that belongs to a desktop pet", async () => {
    stubSinglePetServer();
    renderView();
    await screen.findByTestId("pets-active-card");
    for (const id of [
      "pets-visibility",
      "pets-style-notice",
      "pets-use-pet",
      "pets-settings-panel",
      "pets-size",
      "pets-bubble",
      "pets-strip-always",
    ]) {
      expect(screen.queryByTestId(id)).toBeNull();
    }
  });
});
