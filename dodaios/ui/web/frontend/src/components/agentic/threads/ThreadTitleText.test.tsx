import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, render } from "@testing-library/react";
import type { AgentChatSession } from "@/lib/agentChatApi";
import { applySessionPatch, isTitlePatch, mergeSessionRow } from "@/store/agentChatRows";
import { ThreadTitleText } from "./ThreadTitleText";
import { isThreadTitlePending } from "./threadModel";
import {
  CARET_LINGER_MS,
  observeThreadTitle,
  resetThreadTitleRevealsForTests,
  revealDurationMs,
  revealedCharCount,
} from "./threadTitleReveal";

function makeSession(overrides: Partial<AgentChatSession> = {}): AgentChatSession {
  return {
    session_id: "sess-1",
    title: "Can you fix the sidebar animation",
    cli_title: "",
    provider: "antigravity",
    model: "",
    effort: "",
    cwd: "/repo",
    permission_mode: "build",
    vendor_session: "v-1",
    created_ms: 1000,
    updated_ms: 2000,
    message_count: 1,
    preview: "",
    running: true,
    title_pending: true,
    ...overrides,
  };
}

describe("ThreadTitleText and threadTitleReveal", () => {
  beforeEach(() => {
    resetThreadTitleRevealsForTests();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    resetThreadTitleRevealsForTests();
  });

  it("shows a sleek skeleton bar instead of raw prompt text while waiting for any coding agent's native title", () => {
    const providers = [
      "claude-api",
      "openai-codex",
      "cursor",
      "opencode",
      "kimi",
      "glm",
      "grok-build",
      "antigravity",
      "deepseek-harness",
      "devin",
    ];
    for (const [idx, provider] of providers.entries()) {
      const { container, unmount } = render(
        <ThreadTitleText
          session={makeSession({
            session_id: `sess-${idx}`,
            provider,
            title: "First words of user prompt",
            cli_title: "",
            title_pending: true,
          })}
        />,
      );
      const outer = container.querySelector('[data-title-state="pending"]');
      expect(outer).not.toBeNull();
      expect(outer?.querySelector(".thread-title-skeleton")).not.toBeNull();
      expect(outer?.textContent).toBe("");
      expect(outer?.getAttribute("aria-label")).toBe("First words of user prompt");
      unmount();
    }
  });

  it("derives pending cleanly when title_pending is omitted by an older backend", () => {
    expect(
      isThreadTitlePending(makeSession({ title_pending: undefined, running: true, message_count: 1 })),
    ).toBe(true);
    expect(
      isThreadTitlePending(makeSession({ title_pending: undefined, running: false, message_count: 1 })),
    ).toBe(false);
    expect(
      isThreadTitlePending(makeSession({ title_pending: true, cli_title: "Named Thread" })),
    ).toBe(false);
    // Resumed multi-turn threads keep their visible title instead of flashing a skeleton.
    expect(
      isThreadTitlePending(makeSession({ title_pending: true, running: true, message_count: 20 })),
    ).toBe(false);
    expect(
      isThreadTitlePending(makeSession({ title_pending: undefined, running: true, message_count: 38 })),
    ).toBe(false);
  });

  it("does not trigger typewriter animation on initial mount for already-named threads", () => {
    const { container } = render(
      <ThreadTitleText
        session={makeSession({
          session_id: "existing-1",
          cli_title: "Existing Native Title",
          title_pending: false,
          running: false,
        })}
      />,
    );
    expect(container.querySelector('[data-title-state="typing"]')).toBeNull();
    expect(container.querySelector('[data-title-state="pending"]')).toBeNull();
    expect(container.textContent).toBe("Existing Native Title");
  });

  it("reveals a newly arrived cli_title with a hand-typed animation and settles cleanly", () => {
    let now = 1000;
    vi.spyOn(performance, "now").mockImplementation(() => now);
    const frames: FrameRequestCallback[] = [];
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      frames.push(cb);
      return frames.length;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});

    const session = makeSession({
      session_id: "fresh-1",
      title: "Fix the sidebar title animation please",
      cli_title: "",
      title_pending: true,
    });
    const { container, rerender } = render(<ThreadTitleText session={session} />);
    expect(container.querySelector('[data-title-state="pending"]')).not.toBeNull();

    // Native title arrives from the coding agent
    const generated = "Sidebar Title Animation";
    rerender(
      <ThreadTitleText
        session={{ ...session, cli_title: generated, title_pending: false }}
      />,
    );

    const typingEl = container.querySelector('[data-title-state="typing"]');
    expect(typingEl).not.toBeNull();
    expect(typingEl?.getAttribute("aria-label")).toBe(generated);
    expect(typingEl?.querySelector(".thread-title-caret")).not.toBeNull();
    // At t=0 only the opening character is shown
    expect(typingEl?.textContent?.length).toBeLessThan(generated.length);

    // Advance halfway through typing
    const duration = revealDurationMs(generated);
    now = 1000 + Math.floor(duration / 2);
    act(() => {
      const cb = frames.shift();
      cb?.(now);
    });
    const midText = container.querySelector('[data-title-state="typing"]')?.textContent ?? "";
    expect(midText.length).toBeGreaterThan(1);
    expect(midText.length).toBeLessThan(generated.length);

    // Advance past typing + caret linger
    now = 1000 + duration + CARET_LINGER_MS + 10;
    act(() => {
      const cb = frames.shift();
      cb?.(now);
    });
    expect(container.querySelector('[data-title-state="typing"]')).toBeNull();
    expect(container.textContent).toBe(generated);
  });

  it("does not trigger typewriter animation on manual rename", () => {
    const session = makeSession({
      session_id: "rename-1",
      title: "Original prompt",
      cli_title: "",
      title_pending: false,
      running: false,
    });
    const { container, rerender } = render(<ThreadTitleText session={session} />);
    rerender(
      <ThreadTitleText
        session={{ ...session, title: "My Custom Name", cli_title: "", title_pending: false }}
      />,
    );
    expect(container.querySelector('[data-title-state="typing"]')).toBeNull();
    expect(container.textContent).toBe("My Custom Name");
  });

  it("skips typing animation when prefers-reduced-motion is enabled", () => {
    const origMatchMedia = window.matchMedia;
    window.matchMedia = vi.fn().mockReturnValue({
      matches: true,
      media: "(prefers-reduced-motion: reduce)",
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }) as unknown as typeof window.matchMedia;
    try {
      const session = makeSession({ session_id: "rm-1", cli_title: "", title_pending: true });
      const { container, rerender } = render(<ThreadTitleText session={session} />);
      rerender(
        <ThreadTitleText
          session={{ ...session, cli_title: "Instant Title", title_pending: false }}
        />,
      );
      expect(container.querySelector('[data-title-state="typing"]')).toBeNull();
      expect(container.textContent).toBe("Instant Title");
    } finally {
      window.matchMedia = origMatchMedia;
    }
  });

  it("paces character reveal smoothly and handles surrogate pairs safely", () => {
    expect(revealedCharCount("Hi", 0, 300)).toBe(1);
    expect(revealedCharCount("Hi", 300, 300)).toBe(2);
    expect(observeThreadTitle("s-a", "", 0)).toBeNull();
    const rev = observeThreadTitle("s-a", "Fix 🚀 Bug", 100);
    expect(rev?.title).toBe("Fix 🚀 Bug");
    expect(Array.from("Fix 🚀 Bug").slice(0, revealedCharCount("Fix 🚀 Bug", 150, rev!.durationMs)).join("")).not.toContain("\uFFFD");
  });

  it("clears title_pending in applySessionPatch and mergeSessionRow when cli_title arrives or session is renamed", () => {
    const row = makeSession({ cli_title: "", title_pending: true });
    const withTitle = applySessionPatch(row, { cli_title: "Generated Title" });
    expect(withTitle.title_pending).toBe(false);
    expect(isTitlePatch("session_updated", { title_pending: false })).toBe(true);

    const renamed = applySessionPatch(row, { title: "Manual Name" });
    expect(renamed.cli_title).toBe("");
    expect(renamed.title_pending).toBe(false);

    const merged = mergeSessionRow(row, { ...row, cli_title: "From Poll", title_pending: undefined });
    expect(merged.title_pending).toBe(false);
  });
});
