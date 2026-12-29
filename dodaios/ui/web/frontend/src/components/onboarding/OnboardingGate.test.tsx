import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

vi.mock("./setup/SetupTour", () => ({
  SetupTour: ({
    preview,
    startAt,
    onFinished,
  }: {
    preview: boolean;
    startAt?: string;
    onFinished: (opts?: { restartRequired?: boolean }) => void;
  }) => (
    <div>
      <button type="button" data-testid="guide" data-preview={String(preview)} data-start={startAt ?? ""} onClick={() => onFinished({ restartRequired: false })}>
        guide
      </button>
      <button type="button" data-testid="guide-restart" onClick={() => onFinished({ restartRequired: true })}>
        guide-restart
      </button>
    </div>
  ),
}));
vi.mock("./setup/SectionWalk", () => ({
  SectionWalk: ({ onDone }: { onDone: () => void }) => (
    <button type="button" data-testid="tour" onClick={onDone}>
      tour
    </button>
  ),
}));

import { OnboardingGate } from "./OnboardingGate";
import { SETUP_REPLAY_EVENT, TOUR_START_EVENT } from "./tourEvents";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const base = {
  current_step: null,
  skipped_steps: [],
  terms: { accepted: false, accepted_version: null, current_version: "1.0" },
  wake_word_acknowledged: false,
  legal_references: [],
  steps: ["name"],
};

function stub(state: object | "error") {
  const fetchMock = vi.fn().mockImplementation(() =>
    state === "error"
      ? Promise.reject(new Error("net"))
      : Promise.resolve({ ok: true, json: () => Promise.resolve(state) }),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

it("shows the guide while setup is not complete", async () => {
  stub({ ...base, completed: false, tour_completed: false });
  render(<OnboardingGate />);
  await waitFor(() => expect(screen.getByTestId("guide")).toBeDefined());
  // A first run is real: it completes and restarts once its walk ends.
  expect(screen.getByTestId("guide").dataset.preview).toBe("false");
  expect(screen.queryByTestId("tour")).toBeNull();
});

it("keeps a fresh install's IDE free of the guide", async () => {
  stub({ ...base, completed: false, tour_completed: false });
  const { rerender } = render(<OnboardingGate activeSection="agentic-ide" />);
  await waitFor(() => expect(screen.queryByTestId("guide")).toBeNull());
  rerender(<OnboardingGate activeSection="chats" />);
  await waitFor(() => expect(screen.getByTestId("guide")).toBeDefined());
});

it("tours the app once setup is complete and the tour is not seen", async () => {
  stub({ ...base, completed: true, tour_completed: false });
  render(<OnboardingGate activeSection="chats" />);
  await waitFor(() => expect(screen.getByTestId("tour")).toBeDefined());
  expect(screen.queryByTestId("guide")).toBeNull();
});

it("records the tour and closes it when it ends", async () => {
  const fetchMock = stub({ ...base, completed: true, tour_completed: false });
  render(<OnboardingGate activeSection="chats" />);
  const tour = await screen.findByTestId("tour");
  act(() => tour.click());
  await waitFor(() => expect(screen.queryByTestId("tour")).toBeNull());
  expect(fetchMock).toHaveBeenCalledWith("/api/onboarding/tour-complete", expect.objectContaining({ method: "POST" }));
});

it("does not start the automatic tour inside the IDE", async () => {
  stub({ ...base, completed: true, tour_completed: false });
  render(<OnboardingGate activeSection="agentic-ide" />);
  await new Promise((r) => setTimeout(r, 20));
  expect(screen.queryByTestId("tour")).toBeNull();
});

it("renders nothing when setup and tour are done", async () => {
  stub({ ...base, completed: true, tour_completed: true });
  render(<OnboardingGate />);
  await new Promise((r) => setTimeout(r, 20));
  expect(screen.queryByTestId("guide")).toBeNull();
  expect(screen.queryByTestId("tour")).toBeNull();
});

it("never tours on a backend that does not report the tour", async () => {
  // An older backend: `tour_completed` is absent, not false.
  stub({ ...base, completed: true });
  render(<OnboardingGate />);
  await new Promise((r) => setTimeout(r, 20));
  expect(screen.queryByTestId("tour")).toBeNull();
});

it("replays the tour on request from Settings", async () => {
  stub({ ...base, completed: true, tour_completed: true });
  render(<OnboardingGate activeSection="profile" />);
  await new Promise((r) => setTimeout(r, 20));
  expect(screen.queryByTestId("tour")).toBeNull();
  act(() => {
    window.dispatchEvent(new CustomEvent(TOUR_START_EVENT));
  });
  await waitFor(() => expect(screen.getByTestId("tour")).toBeDefined());
});

it("fails open (renders nothing) on a fetch error", async () => {
  stub("error");
  render(<OnboardingGate />);
  await waitFor(() => expect(screen.queryByTestId("guide")).toBeNull(), { timeout: 500 });
});

it("closes the guide when setup completes", async () => {
  stub({ ...base, completed: false, tour_completed: false });
  render(<OnboardingGate />);
  await waitFor(() => expect(screen.getByTestId("guide")).toBeDefined());
  act(() => {
    window.dispatchEvent(new CustomEvent("jarvis:onboarding-changed"));
  });
  await waitFor(() => expect(screen.queryByTestId("guide")).toBeNull());
});

/** A backend whose answer the test can change between two looks. */
function stubLive(first: object) {
  const answer: { state: object | "error" } = { state: first };
  const fetchMock = vi.fn().mockImplementation(() =>
    answer.state === "error"
      ? Promise.reject(new Error("net"))
      : Promise.resolve({ ok: true, json: () => Promise.resolve(answer.state) }),
  );
  vi.stubGlobal("fetch", fetchMock);
  return { answer, fetchMock };
}

it("closes the guide on focus once another window finished setup", async () => {
  const { answer } = stubLive({ ...base, completed: false, tour_completed: false });
  render(<OnboardingGate />);
  await screen.findByTestId("guide");
  answer.state = { ...base, completed: true, tour_completed: true };
  act(() => {
    window.dispatchEvent(new Event("focus"));
  });
  await waitFor(() => expect(screen.queryByTestId("guide")).toBeNull());
  expect(screen.queryByTestId("tour")).toBeNull();
});

it("keeps the guide on focus while setup is still open everywhere", async () => {
  const { fetchMock } = stubLive({ ...base, completed: false, tour_completed: false });
  render(<OnboardingGate />);
  await screen.findByTestId("guide");
  const before = fetchMock.mock.calls.length;
  act(() => {
    window.dispatchEvent(new Event("focus"));
  });
  await waitFor(() => expect(fetchMock.mock.calls.length).toBe(before + 1));
  await new Promise((r) => setTimeout(r, 20));
  expect(screen.getByTestId("guide")).toBeDefined();
});

it("keeps the guide when the look on focus fails", async () => {
  const { answer, fetchMock } = stubLive({ ...base, completed: false, tour_completed: false });
  render(<OnboardingGate />);
  await screen.findByTestId("guide");
  answer.state = "error";
  const before = fetchMock.mock.calls.length;
  act(() => {
    window.dispatchEvent(new Event("focus"));
  });
  await waitFor(() => expect(fetchMock.mock.calls.length).toBe(before + 1));
  await new Promise((r) => setTimeout(r, 20));
  expect(screen.getByTestId("guide")).toBeDefined();
});

it("does not ask the backend on focus once setup is done", async () => {
  const { fetchMock } = stubLive({ ...base, completed: true, tour_completed: true });
  render(<OnboardingGate />);
  await waitFor(() => expect(fetchMock).toHaveBeenCalled());
  await new Promise((r) => setTimeout(r, 20));
  const before = fetchMock.mock.calls.length;
  act(() => {
    window.dispatchEvent(new Event("focus"));
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await new Promise((r) => setTimeout(r, 20));
  expect(fetchMock.mock.calls.length).toBe(before);
});

it("replays the setup on a finished install without completing it", async () => {
  stub({ ...base, completed: true, tour_completed: true });
  window.history.replaceState(null, "", "/?onboarding=force");
  try {
    render(<OnboardingGate activeSection="chats" />);
    await waitFor(() => expect(screen.getByTestId("guide").dataset.preview).toBe("true"));
  } finally {
    window.history.replaceState(null, "", "/");
  }
});

it("replays setup from the first step on request from Settings", async () => {
  stub({ ...base, completed: true, tour_completed: true });
  render(<OnboardingGate activeSection="profile" />);
  await new Promise((r) => setTimeout(r, 20));
  expect(screen.queryByTestId("guide")).toBeNull();
  act(() => {
    window.dispatchEvent(new CustomEvent(SETUP_REPLAY_EVENT));
  });
  await waitFor(() => expect(screen.getByTestId("guide").dataset.preview).toBe("true"));
  expect(screen.getByTestId("guide").dataset.start).toBe("");
});

it("completes a real first run when setup ends, marking tour complete first with restart_required=false", async () => {
  const fetchMock = stub({ ...base, completed: false, tour_completed: false });
  render(<OnboardingGate activeSection="chats" />);
  const guide = await screen.findByTestId("guide");
  const urls = () => fetchMock.mock.calls.map((c) => String(c[0]));
  // Nothing completes (and nothing restarts) while the guide is still showing.
  expect(urls()).not.toContain("/api/onboarding/complete");
  act(() => guide.click());
  await waitFor(() => expect(urls()).toContain("/api/onboarding/complete"));
  expect(urls().indexOf("/api/onboarding/tour-complete")).toBeLessThan(urls().indexOf("/api/onboarding/complete"));
  const completeCall = fetchMock.mock.calls.find((c) => String(c[0]) === "/api/onboarding/complete");
  expect(JSON.parse(String(completeCall?.[1]?.body))).toEqual({ restart_required: false });
  expect(screen.queryByTestId("guide")).toBeNull();
  expect(screen.queryByTestId("tour")).toBeNull();
});

it("forwards restart_required=true when a restart-requiring setting changed during setup", async () => {
  const fetchMock = stub({ ...base, completed: false, tour_completed: false });
  render(<OnboardingGate activeSection="chats" />);
  const guideRestart = await screen.findByTestId("guide-restart");
  act(() => guideRestart.click());
  await waitFor(() =>
    expect(fetchMock.mock.calls.some((c) => String(c[0]) === "/api/onboarding/complete")).toBe(true),
  );
  const completeCall = fetchMock.mock.calls.find((c) => String(c[0]) === "/api/onboarding/complete");
  expect(JSON.parse(String(completeCall?.[1]?.body))).toEqual({ restart_required: true });
});

it("never completes onboarding after a replayed setup", async () => {
  const fetchMock = stub({ ...base, completed: true, tour_completed: true });
  render(<OnboardingGate activeSection="chats" />);
  await new Promise((r) => setTimeout(r, 20));
  act(() => {
    window.dispatchEvent(new CustomEvent(SETUP_REPLAY_EVENT));
  });
  const guide = await screen.findByTestId("guide");
  act(() => guide.click());
  await waitFor(() => expect(screen.queryByTestId("guide")).toBeNull());
  await new Promise((r) => setTimeout(r, 20));
  const urls = fetchMock.mock.calls.map((c) => String(c[0]));
  expect(urls).not.toContain("/api/onboarding/complete");
  expect(urls).not.toContain("/api/onboarding/tour-complete");
});
