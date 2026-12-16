import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { closeHiddenWindows } = require("../window_lifecycle.js");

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
