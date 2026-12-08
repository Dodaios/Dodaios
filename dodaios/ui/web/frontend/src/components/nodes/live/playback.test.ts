import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  LIVE_TIMING,
  LivePlayer,
  changedElements,
  elementForPath,
  readingOrder,
  revealDelays,
  unitsFor,
  THINKING_AFTER_MS,
  type PresenceElements,
} from "./playback";
import { defaultReveal } from "./reveal";

function html(markup: string): HTMLElement {
  const root = document.createElement("div");
  root.innerHTML = markup;
  document.body.appendChild(root);
  return root;
}

afterEach(() => {
  document.body.innerHTML = "";
  vi.useRealTimers();
});

describe("the cadence", () => {
  it("plays units 90 ms apart, and compresses a long batch to three seconds", () => {
    expect(revealDelays(0)).toEqual([]);
    expect(revealDelays(1)).toEqual([0]);
    expect(revealDelays(4)).toEqual([0, 90, 180, 270]);
    const long = revealDelays(200);
    expect(long[long.length - 1] + LIVE_TIMING.fadeMs).toBeLessThanOrEqual(LIVE_TIMING.maxBatchMs);
    expect(long[1]).toBeLessThan(LIVE_TIMING.staggerMs);
  });
});

describe("finding what a batch wrote", () => {
  it("orders elements as they are read, each once, outer ones only", () => {
    const root = html("<p id=a>A</p><p id=b><b id=c>C</b></p>");
    const [a, b, c] = ["a", "b", "c"].map((id) => root.querySelector(`#${id}`)!);
    expect(readingOrder([c, b, a, b])).toEqual([a, b]);
  });

  it("takes added blocks and rewritten text from the DOM changes, in reading order", async () => {
    const root = html("<p id=first>One</p>");
    const records: MutationRecord[] = [];
    const watch = new MutationObserver((r) => records.push(...r));
    watch.observe(root, { childList: true, characterData: true, subtree: true });
    const added = document.createElement("p");
    added.textContent = "Two";
    root.appendChild(added);
    root.querySelector("#first")!.firstChild!.nodeValue = "One, rewritten";
    await Promise.resolve();
    records.push(...watch.takeRecords());
    watch.disconnect();
    expect(changedElements(records, root)).toEqual([root.querySelector("#first"), added]);
  });

  it("leaves out what has nothing to see and what is pinned in place", async () => {
    const root = html("<div id=body></div>");
    const records: MutationRecord[] = [];
    const watch = new MutationObserver((r) => records.push(...r));
    watch.observe(root, { childList: true, subtree: true });
    const empty = document.createElement("div");
    const row = document.createElement("div");
    row.textContent = "Rent";
    const total = document.createElement("div");
    total.textContent = "Sum";
    total.style.position = "sticky";
    root.append(empty, row, total);
    await Promise.resolve();
    records.push(...watch.takeRecords());
    watch.disconnect();
    expect(changedElements(records, root)).toEqual([row]);
  });

  it("finds a marked element by its path, or by the nearest marked parent path", () => {
    const root = html('<table><tr data-live-path="/rows/0"><td>a</td></tr><tr data-live-path="/rows/1"><td data-live-path="/rows/1/0">b</td></tr></table>');
    expect(elementForPath(root, "/rows/1/0")?.textContent).toBe("b");
    expect(elementForPath(root, "/rows/0/3")?.getAttribute("data-live-path")).toBe("/rows/0");
    expect(elementForPath(root, "/title")).toBeNull();
  });

  it("turns steps into units: paths, selectors and what changed; a step that finds nothing is left out", () => {
    const root = html('<h1 class="t">T</h1><p data-live-path="/blocks/0">x</p>');
    const changed = [root.querySelector("p")!];
    const units = unitsFor(
      [
        { target: { selector: ".t" }, label: "Title" },
        { target: { path: "/blocks/0/text" } },
        { target: { path: "/missing" } },
        ...defaultReveal.steps({ type: "docs", previous: null, next: {}, ops: null, initial: false, root }),
      ],
      root,
      changed,
    );
    expect(units.map((u) => u.elements[0].tagName)).toEqual(["H1", "P", "P"]);
    expect(units[0].label).toBe("Title");
  });
});

describe("the player", () => {
  let host: HTMLElement;
  let view: PresenceElements;
  const animate = vi.fn(() => ({ cancel: vi.fn() }) as unknown as Animation);

  beforeEach(() => {
    vi.useFakeTimers();
    host = html("");
    const make = () => host.appendChild(document.createElement("div"));
    view = { cursor: make(), frame: make(), tag: make() };
    animate.mockClear();
  });

  function units(n: number) {
    const root = html(Array.from({ length: n }, (_, i) => `<p>${i}</p>`).join(""));
    const elements = [...root.querySelectorAll("p")];
    for (const el of elements) (el as unknown as { animate: typeof animate }).animate = animate;
    return elements.map((el) => ({ elements: [el] }));
  }

  it("hides a batch and fades it back unit by unit, then waits for the next edit", () => {
    const player = new LivePlayer(host, view, () => false);
    player.play(units(3));
    // Three holds; nothing faded in yet but the first unit (at 0 ms).
    expect(host.dataset.phase).toBe("writing");
    vi.advanceTimersByTime(LIVE_TIMING.staggerMs * 3);
    expect(player.playing).toBe(false);
    // The tag says the agent is working only after a quiet moment, never between quick batches.
    expect(host.dataset.phase).toBe("writing");
    vi.advanceTimersByTime(THINKING_AFTER_MS);
    expect(host.dataset.phase).toBe("thinking");
    // 3 holds + 3 fades.
    expect(animate).toHaveBeenCalledTimes(6);
    player.destroy();
  });

  it("keeps writing while a unit's own motion still runs after its turn came", () => {
    const player = new LivePlayer(host, view, () => false);
    const [unit] = units(1);
    let finished = false;
    const motion = {
      durationMs: 1_000,
      steps: 4,
      prepare: vi.fn(),
      start: vi.fn(),
      advance: vi.fn(),
      finish: vi.fn(() => {
        finished = true;
      }),
    };
    player.play([{ ...unit, motion }]);
    vi.advanceTimersByTime(10);
    // Revealed, but its text is still being written: no "working" status yet.
    expect(motion.start).toHaveBeenCalled();
    expect(player.playing).toBe(true);
    vi.advanceTimersByTime(THINKING_AFTER_MS);
    expect(host.dataset.phase).toBe("writing");
    vi.advanceTimersByTime(LIVE_TIMING.maxBatchMs);
    expect(finished).toBe(true);
    expect(player.playing).toBe(false);
    vi.advanceTimersByTime(THINKING_AFTER_MS);
    expect(host.dataset.phase).toBe("thinking");
    player.destroy();
  });

  it("shows nothing until it has placed the cursor on something written", () => {
    const player = new LivePlayer(host, view, () => false);
    expect(host.dataset.placed).toBe("false");
    player.destroy();
    expect(host.dataset.placed).toBe("false");
  });

  it("finishes at once when the person acts, and stops following the writing", () => {
    const player = new LivePlayer(host, view, () => false);
    player.play(units(10));
    player.interrupt();
    expect(player.playing).toBe(false);
    expect(player.following).toBe(false);
    player.destroy();
  });

  it("plays a unit's own motion with its fade and calls its hook as it is revealed", () => {
    const player = new LivePlayer(host, view, () => false);
    const [unit] = units(1);
    const enter = vi.fn(() => [{ opacity: 0 }, { opacity: 1 }] as Keyframe[]);
    const onReveal = vi.fn();
    player.play([{ ...unit, enter, onReveal }]);
    vi.advanceTimersByTime(10);
    expect(onReveal).toHaveBeenCalledWith(unit.elements[0]);
    expect(enter).toHaveBeenCalledWith(unit.elements[0]);
    // hold + fade + the unit's own motion.
    expect(animate).toHaveBeenCalledTimes(3);
    player.destroy();
  });

  it("calls the hook but plays no motion with reduced motion", () => {
    const player = new LivePlayer(host, view, () => true);
    const [unit] = units(1);
    const enter = vi.fn(() => [{ opacity: 0 }] as Keyframe[]);
    const onReveal = vi.fn();
    player.play([{ ...unit, enter, onReveal }]);
    expect(onReveal).toHaveBeenCalledTimes(1);
    expect(enter).not.toHaveBeenCalled();
    player.destroy();
  });

  it("shows the batch at once with reduced motion", () => {
    const player = new LivePlayer(host, view, () => true);
    player.play(units(4));
    expect(player.playing).toBe(false);
    expect(animate).not.toHaveBeenCalled();
    player.destroy();
  });
  it("runs a unit's own motion on its turn, and never hides one that is already on screen", () => {
    const player = new LivePlayer(host, view, () => false);
    const [a, b] = units(2);
    const onReveal = vi.fn();
    player.play([{ ...a, onReveal }, { ...b, visible: true, onReveal }]);
    // One hold (the first unit); the visible unit is not hidden.
    expect(animate).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(LIVE_TIMING.staggerMs * 2);
    expect(onReveal).toHaveBeenCalledTimes(2);
    expect(onReveal).toHaveBeenCalledWith(a.elements[0]);
    // Hold + fade of the first unit only.
    expect(animate).toHaveBeenCalledTimes(2);
    player.destroy();
  });

  it("carries a step's own motion, visibility and solo frame into its unit", () => {
    const root = html("<p>x</p>");
    const onReveal = vi.fn();
    const [unit] = unitsFor([{ target: { selector: "p" }, onReveal, visible: true, solo: true }], root, []);
    expect(unit).toMatchObject({ visible: true, solo: true, onReveal });
  });
});

describe("where the cursor rests", () => {
  it("finds the last written text, not an editor's control or a chart's labels", async () => {
    const { textEnd } = await import("./playback");
    const root = document.createElement("div");
    root.innerHTML = `<table><tr><td>Filter</td><td id="last">388</td></tr></table><button>Add row</button><svg><text>60</text></svg>`;
    document.body.appendChild(root);
    const seen: string[] = [];
    const original = document.createRange.bind(document);
    document.createRange = () => {
      const range = original();
      const setStart = range.setStart.bind(range);
      range.setStart = (node: Node, offset: number) => {
        seen.push(node.textContent ?? "");
        setStart(node, offset);
      };
      return range;
    };
    try {
      textEnd(root);
    } finally {
      document.createRange = original;
      root.remove();
    }
    expect(seen).toEqual(["388"]);
  });
});

describe("the arrow's own motion", () => {
  it("shakes once when the agent starts to think, and not with reduced motion", () => {
    vi.useFakeTimers();
    const host = document.createElement("div");
    document.body.appendChild(host);
    host.dataset.building = "true";
    const make = () => host.appendChild(document.createElement("div"));
    const art = make();
    const shake = vi.fn(() => ({ cancel: vi.fn() }) as unknown as Animation);
    (art as unknown as { animate: typeof shake }).animate = shake;
    const root = document.createElement("div");
    root.innerHTML = "<p>x</p>";
    document.body.appendChild(root);
    const p = root.querySelector("p")!;
    (p as unknown as { animate: typeof shake }).animate = vi.fn(() => ({ cancel: vi.fn() }) as unknown as Animation);

    const player = new LivePlayer(host, { cursor: make(), frame: make(), tag: make(), art }, () => false);
    host.dataset.placed = "true";
    player.play([{ elements: [p] }]);
    vi.advanceTimersByTime(LIVE_TIMING.staggerMs + THINKING_AFTER_MS + 10);
    expect(host.dataset.phase).toBe("thinking");
    expect(shake).toHaveBeenCalledTimes(1);
    player.destroy();

    shake.mockClear();
    const calm = new LivePlayer(host, { cursor: make(), frame: make(), tag: make(), art }, () => true);
    host.dataset.placed = "true";
    calm.play([{ elements: [p] }]);
    vi.advanceTimersByTime(THINKING_AFTER_MS + 10);
    expect(shake).not.toHaveBeenCalled();
    calm.destroy();
    vi.useRealTimers();
  });

  it("pauses auto-follow on scroll without finishing the running playback", () => {
    vi.useFakeTimers();
    const host = document.createElement("div");
    document.body.appendChild(host);
    const make = () => host.appendChild(document.createElement("div"));
    const root = document.createElement("div");
    root.innerHTML = "<p>a</p><p>b</p>";
    document.body.appendChild(root);
    const els = [...root.querySelectorAll("p")];
    for (const el of els) (el as unknown as { animate: unknown }).animate = vi.fn(() => ({ cancel: vi.fn() }));
    const player = new LivePlayer(host, { cursor: make(), frame: make(), tag: make() }, () => false);
    player.play(els.map((el) => ({ elements: [el] })));
    expect(player.playing).toBe(true);
    expect(player.following).toBe(true);
    player.pauseFollowing();
    expect(player.following).toBe(false);
    expect(player.playing).toBe(true);
    player.destroy();
    vi.useRealTimers();
  });

  it("places the cursor near the center in standby before the first edit arrives", () => {
    const host = document.createElement("div");
    Object.defineProperty(host, "clientWidth", { value: 800, configurable: true });
    Object.defineProperty(host, "clientHeight", { value: 600, configurable: true });
    host.getBoundingClientRect = () => new DOMRect(0, 0, 800, 600);
    document.body.appendChild(host);
    const make = () => host.appendChild(document.createElement("div"));
    const cursor = make();
    const player = new LivePlayer(host, { cursor, frame: make(), tag: make() }, () => false);
    expect(host.dataset.placed).toBe("false");
    player.standby();
    expect(host.dataset.placed).toBe("true");
    expect(host.dataset.phase).toBe("thinking");
    expect(cursor.style.transform).toBe("translate3d(352.0px, 252.0px, 0)");
    player.destroy();
  });

  it("syncs frame synchronously on scroll and clips cleanly beneath a sticky table header", () => {
    vi.useFakeTimers();
    const wrapper = document.createElement("div");
    const scroller = document.createElement("div");
    scroller.style.overflowY = "auto";
    scroller.getBoundingClientRect = () => new DOMRect(0, 0, 500, 300);

    const table = document.createElement("table");
    const thead = document.createElement("thead");
    thead.style.position = "sticky";
    thead.getBoundingClientRect = () => new DOMRect(0, 0, 500, 40);
    const tbody = document.createElement("tbody");
    const row = document.createElement("tr");
    row.textContent = "Row";
    (row as unknown as { animate: unknown }).animate = vi.fn(() => ({ cancel: vi.fn() }));
    let rowTop = 100;
    row.getBoundingClientRect = () => new DOMRect(0, rowTop, 400, 50);
    tbody.appendChild(row);
    table.append(thead, tbody);
    scroller.appendChild(table);

    const host = document.createElement("div");
    Object.defineProperty(host, "clientWidth", { value: 500, configurable: true });
    Object.defineProperty(host, "clientHeight", { value: 300, configurable: true });
    host.getBoundingClientRect = () => new DOMRect(0, 0, 500, 300);
    const make = () => host.appendChild(document.createElement("div"));
    const frame = make();
    wrapper.append(scroller, host);
    document.body.appendChild(wrapper);

    const player = new LivePlayer(host, { cursor: make(), frame, tag: make() }, () => false);
    player.play([{ elements: [row] }]);
    vi.advanceTimersByTime(LIVE_TIMING.staggerMs + 50);

    // Scroll so the row slides partially underneath the 40px sticky thead (top=20..70 -> clipped to 40..70).
    rowTop = 20;
    scroller.dispatchEvent(new Event("scroll", { bubbles: false }));

    expect(frame.dataset.shown).toBe("true");
    // Clipped top=40 minus FRAME_PAD(6) = 34px; clipped height=30 plus 2*FRAME_PAD(12) = 42px.
    expect(frame.style.transform).toBe("translate3d(1.0px, 34.0px, 0)");
    expect(Number.parseFloat(frame.style.height)).toBe(42);

    player.destroy();
    vi.useRealTimers();
  });
});
