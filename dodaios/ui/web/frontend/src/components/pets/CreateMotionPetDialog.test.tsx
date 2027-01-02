import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { CreateMotionPetDialog } from "@/components/pets/CreateMotionPetDialog";
import type { MotionPet } from "@/lib/petsApi";

function video(name: string, bytes = 64, type = "video/mp4"): File {
  return new File([new Uint8Array(bytes)], name, { type });
}

function renderDialog(onCreated = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <CreateMotionPetDialog open onOpenChange={vi.fn()} onCreated={onCreated} />
    </QueryClientProvider>,
  );
  return onCreated;
}

function addClips(...files: File[]) {
  fireEvent.change(screen.getByTestId("create-motion-pet-clip-input"), { target: { files } });
}

/** The clip pickers are branded comboboxes: open the trigger, then pick the option. */
function pickClip(testId: string, option: string) {
  fireEvent.click(screen.getByTestId(testId));
  fireEvent.click(screen.getByRole("option", { name: option }));
}

const savedPet: MotionPet = {
  id: "u0123456789abcdef", name: "Gabriel", description: "My face.", builtin: false,
  kind: "motion", frame_size: 0, animations: {}, sheet_url: "",
  motion: {
    poster_url: "/api/pets/u0123456789abcdef/media/poster.png?v=1",
    frame: "circle", min_motion_px: 64, focal: [0.5, 0.35], zoom: 1,
    states: {
      idle: {
        clip: "clip-0.mp4", label: "blink loop.mp4",
        url: "/api/pets/u0123456789abcdef/media/clip-0.mp4?v=1",
        loop: true, max_ms: null, from: "idle", focal: [0.5, 0.35], zoom: 1,
      },
      working: {
        clip: "clip-0.mp4", label: "blink loop.mp4",
        url: "/api/pets/u0123456789abcdef/media/clip-0.mp4?v=1",
        loop: true, max_ms: null, from: "idle", focal: [0.5, 0.35], zoom: 1,
      },
    },
  },
};

beforeEach(() => {
  let n = 0;
  URL.createObjectURL = vi.fn(() => `blob:clip-${(n += 1)}`);
  URL.revokeObjectURL = vi.fn();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("CreateMotionPetDialog", () => {
  it("edits an existing pet while uploading only newly chosen clips", async () => {
    const saved = { ...savedPet, name: "Gabriel updated" };
    const fetchSpy = vi.fn(async () => new Response(JSON.stringify(saved)));
    vi.stubGlobal("fetch", fetchSpy);
    const onSaved = vi.fn();
    const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <CreateMotionPetDialog open editingPet={savedPet} onOpenChange={vi.fn()} onCreated={onSaved} />
      </QueryClientProvider>,
    );
    expect((screen.getByTestId("create-motion-pet-name") as HTMLInputElement).value).toBe("Gabriel");
    // The person sees the name they know the clip by, never the stored file name.
    expect((screen.getByTestId("create-motion-pet-clip-label-0") as HTMLInputElement).value).toBe(
      "blink loop.mp4",
    );
    addClips(video("new.webm", 64, "video/webm"));
    expect((screen.getByTestId("create-motion-pet-clip-label-1") as HTMLInputElement).value).toBe(
      "new.webm",
    );
    fireEvent.change(screen.getByTestId("create-motion-pet-clip-label-1"), {
      target: { value: "talking" },
    });
    fireEvent.click(screen.getByTestId("create-motion-pet-state-idle"));
    expect(screen.getByRole("option", { name: "2 · talking" })).toBeTruthy();
    fireEvent.click(screen.getByTestId("create-motion-pet-state-idle"));
    pickClip("create-motion-pet-state-working", "2 · talking");
    fireEvent.click(screen.getByTestId("edit-motion-pet-submit"));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(saved));
    const [url, init] = fetchSpy.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe(`/api/pets/${savedPet.id}/motion`);
    expect(init.method).toBe("PUT");
    const form = init.body as FormData;
    expect(form.get("poster")).toBeNull();
    expect((form.getAll("clips") as File[]).map((file) => file.name)).toEqual(["new.webm"]);
    const table = JSON.parse(form.get("motions") as string);
    expect(table.motions.idle.clip).toBe("clip-0.mp4");
    expect(table.motions.idle.label).toBe("blink loop.mp4");
    expect(table.motions.working.clip).toBe(0);
    expect(table.motions.working.label).toBe("talking");
  });

  it("tells the person their clips stay on this computer", () => {
    renderDialog();
    expect(screen.getByTestId("create-motion-pet-dialog").textContent).toContain(
      "Your clips stay on this computer",
    );
  });

  it("refuses files that are not MP4 or WebM before uploading anything", () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    renderDialog();
    addClips(new File(["x"], "clip.mov", { type: "video/quicktime" }));
    expect(screen.getByRole("alert").textContent).toBe("Choose MP4 or WebM videos.");
    expect(screen.queryByTestId("create-motion-pet-states")).toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("refuses a clip over 8 MB", () => {
    renderDialog();
    addClips(video("big.mp4", 8 * 1024 * 1024 + 1));
    expect(screen.getByRole("alert").textContent).toBe("Each clip may be at most 8 MB.");
  });

  it("plays the first clip while idle and lets every other state borrow by default", () => {
    renderDialog();
    addClips(video("bust.mp4"), video("typing.webm", 64, "video/webm"));
    expect(screen.getByTestId("create-motion-pet-state-idle").textContent).toContain("1 · bust.mp4");
    const working = screen.getByTestId("create-motion-pet-state-working");
    expect(working.textContent).toContain("Borrow");
    fireEvent.click(working);
    expect(screen.getByRole("option", { name: "2 · typing.webm" })).toBeTruthy();
    fireEvent.click(working);
  });

  it("asks for a name and an idle clip before uploading", () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    renderDialog();
    fireEvent.click(screen.getByTestId("create-motion-pet-submit"));
    const alerts = screen.getAllByRole("alert").map((node) => node.textContent);
    expect(alerts).toContain("Give your pet a name.");
    expect(alerts).toContain("Add at least one clip.");
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("uploads only the clips a state uses, with the chosen image as the poster", async () => {
    const created = { id: "u0123456789abcdef", name: "Me", kind: "motion" };
    const fetchSpy = vi.fn(async () => new Response(JSON.stringify(created), { status: 201 }));
    vi.stubGlobal("fetch", fetchSpy);
    const onCreated = renderDialog();

    fireEvent.change(screen.getByTestId("create-motion-pet-name"), { target: { value: "Me" } });
    addClips(video("unused.mp4"), video("bust.mp4"), video("sphere.mp4"));
    pickClip("create-motion-pet-state-idle", "2 · bust.mp4");
    pickClip("create-motion-pet-state-success", "3 · sphere.mp4");
    fireEvent.change(screen.getByTestId("create-motion-pet-poster-input"), {
      target: { files: [new File([new Uint8Array(8)], "me.png", { type: "image/png" })] },
    });
    fireEvent.click(screen.getByTestId("create-motion-pet-submit"));

    await waitFor(() => expect(onCreated).toHaveBeenCalledWith(created));
    const [url, init] = fetchSpy.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/pets/motion");
    const form = init.body as FormData;
    expect((form.getAll("clips") as File[]).map((file) => file.name)).toEqual(["bust.mp4", "sphere.mp4"]);
    const table = JSON.parse(form.get("motions") as string);
    expect(table.frame).toBe("circle");
    expect(table.motions.idle.clip).toBe(0);
    expect(table.motions.idle.label).toBe("bust.mp4");
    expect(table.motions.success.clip).toBe(1);
    expect(table.motions.success.label).toBe("sphere.mp4");
    expect(table.motions.working).toBeUndefined();
    expect(form.get("name")).toBe("Me");
  });
});
