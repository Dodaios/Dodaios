import { PassThrough } from "node:stream";
import { once } from "node:events";
import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { canopyBounds, closeHiddenWindows, watchLauncher } = require("../window_lifecycle.js");

function fakeWindow({ visible, destroyed = false }) {
  return {
    destroyCount: 0,
    isDestroyed() { return destroyed; },
    isVisible() { return visible; },
    destroy() { this.destroyCount += 1; destroyed = true; },
  };
}

test("a hidden helper window does not outlive the main window", () => {
  const prewarmed = fakeWindow({ visible: false });
  const windows = new Map([["quick-chat", prewarmed]]);
  assert.equal(closeHiddenWindows(windows), 1);
  assert.equal(prewarmed.destroyCount, 1);
});

test("a window the person can see is left open", () => {
  const section = fakeWindow({ visible: true });
  const windows = new Map([["agentic-ide", section]]);
  assert.equal(closeHiddenWindows(windows), 0);
  assert.equal(section.destroyCount, 0);
});

test("a minimized campus remains available through the taskbar after closing the editor", () => {
  const campus = fakeWindow({ visible: false });
  campus.isMinimized = () => true;
  assert.equal(closeHiddenWindows(new Map([["canopy", campus]])), 0);
  assert.equal(campus.destroyCount, 0);
});

function display(id, x, y, width, height) {
  return { id, bounds: { x, y, width, height }, workArea: { x, y, width, height: height - 40 } };
}

test("Canopy uses the other display in desktop coordinates, including negative origins", () => {
  const right = display(1, 0, 0, 3840, 2160);
  const left = display(2, -1280, -180, 1280, 720);
  for (const [editor, other] of [[right, left], [left, right]]) {
    const main = { isDestroyed: () => false, getBounds: () => editor.bounds };
    const screen = {
      getAllDisplays: () => [right, left],
      getDisplayMatching: (bounds) => { assert.equal(bounds, editor.bounds); return editor; },
    };
    const bounds = canopyBounds(screen, main);
    const area = other.workArea;
    assert.ok(bounds.x > area.x && bounds.y > area.y);
    assert.ok(bounds.x + bounds.width < area.x + area.width);
    assert.ok(bounds.y + bounds.height < area.y + area.height);
    assert.ok(Math.abs((bounds.height - 76) * 16 / 9 - bounds.width) < 1);
    assert.equal(canopyBounds(screen, main, editor.bounds), null, "preserve manual moves");
  }
});

test("Canopy returns to a usable screen only if its title bar is unreachable", () => {
  const primary = display(1, 0, 0, 1366, 768);
  const screen = { getAllDisplays: () => [primary], getPrimaryDisplay: () => primary };
  const old = display(2, 1366, -100, 1920, 1080);
  const recovered = canopyBounds(screen, null, old.bounds);
  assert.ok(recovered.x >= 0 && recovered.y >= 0);
  assert.ok(recovered.x + recovered.width <= primary.workArea.width);
  assert.ok(recovered.y + recovered.height <= primary.workArea.height);
  assert.equal(canopyBounds(screen, null, recovered), null);
  assert.deepEqual(canopyBounds(screen, null, { ...recovered, y: -320 }), recovered);
});

test("a window that is already gone is skipped, and the map may shrink while it is walked", () => {
  const gone = fakeWindow({ visible: false, destroyed: true });
  const windows = new Map([["gone", gone]]);
  const hidden = {
    isDestroyed: () => false,
    isVisible: () => false,
    // The real "closed" handler removes the window from this map.
    destroy() { windows.delete("quick-chat"); },
  };
  windows.set("quick-chat", hidden);
  assert.equal(closeHiddenWindows(windows), 1);
  assert.equal(gone.destroyCount, 0);
  assert.equal(windows.has("quick-chat"), false);
});

for (const early of [false, true]) {
  test(`shell quits when the launcher exits ${early ? "before" : "after"} startup`, async () => {
    const input = new PassThrough();
    let quits = 0;
    const ended = once(input, "end");
    if (early) input.end();
    watchLauncher({ quit() { quits++; } }, input);
    if (!early) {
      await new Promise(resolve => setImmediate(resolve));
      assert.equal(quits, 0);
      input.end();
    }
    await ended;
    assert.equal(quits, 1);
  });
}
