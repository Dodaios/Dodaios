import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";

// The three data hooks resolve to safe, loaded defaults.
const overlayState = { style: "jarvis_bar" };
const setSoundEffects = vi.fn().mockResolvedValue({ ok: true, enabled: false });

let OverlayTaskbarGroup: typeof import("@/views/settings/OverlayTaskbarGroup").OverlayTaskbarGroup;
let NonePreview: typeof import("@/components/overlay/OverlayStylePreviews").NonePreview;

beforeAll(async () => {
  vi.resetModules();
  // Identity translator so assertions can match exact i18n keys.
  vi.doMock("@/i18n", () => ({
    useT: () => (key: string) => key,
  }));

  // The group reads pushToast from the store; we never trigger it here.
  vi.doMock("@/store/events", () => ({
    useEventStore: (selector: (s: { pushToast: () => void }) => unknown) =>
      selector({ pushToast: vi.fn() }),
  }));

  // Mascot SVG is irrelevant to this group's structure — stub it out.
  vi.doMock("@/components/MascotGigi", () => ({
    MascotGigi: () => <div>MASCOT</div>,
  }));

  vi.doMock("@/hooks/useOverlayStyle", () => ({
    useOverlayStyle: () => ({
      config: { style: overlayState.style, options: ["jarvis_bar", "voice_orb", "none"] },
      loading: false,
      error: null,
      saveStyle: vi.fn(),
    }),
  }));
  vi.doMock("@/hooks/useBarPersistent", () => ({
    useBarPersistent: () => ({ enabled: true, loading: false, setEnabled: vi.fn() }),
  }));
  vi.doMock("@/hooks/useBarFollowCursor", () => ({
    useBarFollowCursor: () => ({ enabled: true, loading: false, setEnabled: vi.fn() }),
  }));
  vi.doMock("@/hooks/useMuteMusic", () => ({
    useMuteMusic: () => ({ enabled: false, loading: false, setEnabled: vi.fn() }),
  }));
  vi.doMock("@/hooks/useSoundEffects", () => ({
    useSoundEffects: () => ({
      enabled: true,
      loading: false,
      setEnabled: setSoundEffects,
    }),
  }));

  ({ OverlayTaskbarGroup } = await import("@/views/settings/OverlayTaskbarGroup"));
  ({ NonePreview } = await import("@/components/overlay/OverlayStylePreviews"));
});

afterAll(() => {
  vi.doUnmock("@/i18n");
  vi.doUnmock("@/store/events");
  vi.doUnmock("@/components/MascotGigi");
  vi.doUnmock("@/hooks/useOverlayStyle");
  vi.doUnmock("@/hooks/useBarPersistent");
  vi.doUnmock("@/hooks/useBarFollowCursor");
  vi.doUnmock("@/hooks/useMuteMusic");
  vi.doUnmock("@/hooks/useSoundEffects");
  vi.resetModules();
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  overlayState.style = "jarvis_bar";
});

describe("OverlayTaskbarGroup", () => {
  it("shows the bar with the voice indicator as the default preview", () => {
    render(<OverlayTaskbarGroup />);
    expect(screen.getByTestId("jarvis-bar-preview")).toBeDefined();
    const bar = screen.getByTestId("jarvis-bar-preview");
    expect(bar.querySelector('[data-testid="bar-preview-levels"]')?.children).toHaveLength(9);
  });

  it("does not offer bar-only controls for another display style", () => {
    overlayState.style = "voice_orb";
    render(<OverlayTaskbarGroup />);
    expect(screen.queryByText("taskbar_view.bar_persistent.title")).toBeNull();
    expect(screen.queryByText("taskbar_view.follow_cursor.title")).toBeNull();
    expect(screen.queryByText("settings_view.bar_size.title")).toBeNull();
    expect(screen.getByText("taskbar_view.mute_music.title")).toBeDefined();
  });
  it("renders the group heading over the style and behaviour cards", () => {
    render(<OverlayTaskbarGroup />);
    expect(
      screen.getByText("settings_view.overlay_taskbar_group_title"),
    ).toBeDefined();
    expect(screen.getByText("settings_view.overlay_style.title")).toBeDefined();
  });

  it("renders the overlay-style panel and all four behavior toggles", () => {
    render(<OverlayTaskbarGroup />);
    expect(screen.getByText("settings_view.overlay_style.title")).toBeDefined();
    expect(screen.getByText("taskbar_view.bar_persistent.title")).toBeDefined();
    expect(screen.getByText("taskbar_view.follow_cursor.title")).toBeDefined();
    expect(screen.getByText("taskbar_view.mute_music.title")).toBeDefined();
    expect(screen.getByText("taskbar_view.sound_effects.title")).toBeDefined();
  });

  it("toggling the sound-effects switch calls the hook with the new value", () => {
    render(<OverlayTaskbarGroup />);
    // Behavior block order: bar_persistent, follow_cursor, mute_music,
    // sound_effects — so the sound-effects switch is still the last one.
    const switches = screen.getAllByRole("switch");
    fireEvent.click(switches[switches.length - 1]);
    expect(setSoundEffects).toHaveBeenCalledWith(false);
  });

  it("offers the three overlay-style options", () => {
    render(<OverlayTaskbarGroup />);
    expect(
      screen.getByText("settings_view.overlay_style.options.jarvis_bar"),
    ).toBeDefined();
    expect(
      screen.getByText("settings_view.overlay_style.options.voice_orb"),
    ).toBeDefined();
    expect(
      screen.getByText("settings_view.overlay_style.options.none"),
    ).toBeDefined();
  });

  it("keeps the None-preview strike line inside its dashed box (no protruding stub)", () => {
    // Render the preview in isolation so the only <line> is the diagonal
    // strike (rendering the whole group also pulls in Lucide icon <line>s).
    const { container } = render(<NonePreview />);
    const lines = container.querySelectorAll("line");
    expect(lines).toHaveLength(1);
    const line = lines[0];
    // The dashed pill box spans y=11..29. Both endpoints of the diagonal
    // strike must stay within that vertical band, otherwise the line sticks
    // out above and below the pill as an unclean stub (regression: was 31/9).
    const y1 = Number(line.getAttribute("y1"));
    const y2 = Number(line.getAttribute("y2"));
    for (const y of [y1, y2]) {
      expect(y).toBeGreaterThanOrEqual(11);
      expect(y).toBeLessThanOrEqual(29);
    }
    // It must also stay symmetric about the box centre (50, 20) so it reads as
    // a clean, centred strike rather than a lopsided slash.
    expect((Number(line.getAttribute("x1")) + Number(line.getAttribute("x2"))) / 2).toBe(50);
    expect((y1 + y2) / 2).toBe(20);
  });
});
