import test from "node:test";
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { barLayout, openBarChat } from "../bar_chat.js";

test("the mask begins at the real pill on a left-hand display and stays on screen", () => {
  const area = { x: -1600, y: 80, width: 1600, height: 900 };
  for (const x of [-1599, -900, -182]) {
    for (const y of [81, 490, 935]) {
      const { bounds, origin } = barLayout(area, { x, y, width: 180, height: 40 });
      assert.equal(bounds.x + origin.x, x);
      assert.equal(bounds.y + origin.y, y);
      assert.ok(bounds.x >= area.x && bounds.x + bounds.width <= 0);
      assert.ok(bounds.y >= area.y && bounds.y + bounds.height <= 980);
    }
  }
});

test("Keep the native bar until ready, reuse the page on collapse and restore the bar on exit", () => {
  const windows = new Map(), events = [], loads = [], origins = [], activity = [];
  class Window extends EventEmitter {
    constructor(options) {
      super();
      this.options = options;
      this.visible = options.show;
      this.bgChanges = [];
      this.webContents = Object.assign(new EventEmitter(), {
        ipc: new EventEmitter(),
        invalidate: () => {},
        setBackgroundThrottling: (throttle) => { this.throttled = throttle; },
        send: (name, value, ticket) => origins.push([name, value, ticket]),
      });
    }
    setBackgroundColor(color) { this.bgChanges.push(color); }
    getSize() { return [424, 476]; }
    isMinimized() { return false; }
    isVisible() { return this.visible; }
    isDestroyed() { return false; }
    setBounds(bounds) { this.bounds = bounds; }
    show() { this.visible = true; this.emit("show"); }
    hide() { this.visible = false; this.emit("hide"); }
    focus() {}
    async loadURL(url) { loads.push(url); }
    destroy() { this.emit("closed"); }
  }
  const input = {
    BrowserWindow: Window, windows, keepOnApp() {}, emit: (event) => events.push(event.visible),
    wireActivity: (child, contents) => (force) => {
      assert.equal(contents(), child.webContents);
      activity.push([force, child.isVisible()]);
    },
    anchor: { x: 120, y: 860, width: 160, height: 32 }, url: "/?view=quick-chat&solo=1",
    screen: {
      screenToDipRect: (_, rect) => rect,
      getDisplayMatching: () => ({ workArea: { x: 0, y: 0, width: 1600, height: 900 } }),
    },
  };
  openBarChat(input);
  const win = windows.get("quick-chat");
  assert.deepEqual(events, []);
  win.webContents.ipc.emit("dodaios:bar-ready");
  assert.deepEqual(events, [], "a window handle is not proof of a painted chat");
  assert.equal(win.throttled, false);
  if (process.platform === "win32") assert.equal(win.options.transparent, false);
  win.webContents.ipc.emit("dodaios:bar-painted", {}, origins[0][2]);
  assert.deepEqual(events, [true]);
  assert.equal(win.throttled, true);
  win.webContents.ipc.emit("dodaios:bar-surface", {}, "#1c1e21");
  win.webContents.ipc.emit("dodaios:bar-surface", {}, "#1c1e21");
  win.webContents.ipc.emit("dodaios:bar-surface", {}, "not-a-color");
  if (process.platform === "win32") assert.deepEqual(win.bgChanges, ["#1c1e21"]);
  win.emit("will-resize");
  assert.equal(win.throttled, false, "resizing suspends background throttling");
  win.emit("resized");
  assert.equal(win.throttled, true, "finishing resize restores background throttling");
  assert.equal(win.bounds.x + origins[0][1].x, 120);
  win.hide();
  assert.equal(openBarChat({ ...input, anchor: { ...input.anchor, x: 720 } }).already_open, true);
  assert.equal(win.bounds.x + origins[1][1].x, 720);
  win.webContents.ipc.emit("dodaios:bar-painted", {}, origins[0][2]);
  assert.deepEqual(events, [true, false], "a stale paint cannot withdraw the bar");
  win.webContents.ipc.emit("dodaios:bar-painted", {}, origins[1][2]);
  assert.deepEqual(activity, [[true, true], [true, true]]);
  assert.deepEqual(loads, [input.url]);
  win.webContents.emit("render-process-gone");
  assert.deepEqual(events, [true, false, true, false]);
  assert.equal(windows.size, 0);
});

test("Prewarming loads the bar chat hidden and throttled, then reveals instantly on first click", () => {
  const windows = new Map(), events = [], loads = [], origins = [];
  class Window extends EventEmitter {
    constructor(options) {
      super();
      this.options = options;
      this.visible = options.show;
      this.webContents = Object.assign(new EventEmitter(), {
        ipc: new EventEmitter(),
        invalidate: () => {},
        setBackgroundThrottling: (throttle) => { this.throttled = throttle; },
        send: (name, value, ticket) => origins.push([name, value, ticket]),
      });
    }
    getSize() { return [424, 476]; }
    isMinimized() { return false; }
    isVisible() { return this.visible; }
    isDestroyed() { return false; }
    setBounds(bounds) { this.bounds = bounds; }
    show() { this.visible = true; this.emit("show"); }
    hide() { this.visible = false; this.emit("hide"); }
    focus() { this.focused = true; }
    async loadURL(url) { loads.push(url); }
    destroy() { this.emit("closed"); }
  }
  const input = {
    BrowserWindow: Window, windows, keepOnApp() {}, emit: (event) => events.push(event.visible),
    anchor: null, url: "/?view=quick-chat&solo=1",
    screen: {
      screenToDipRect: (_, rect) => rect,
      getDisplayMatching: () => ({ workArea: { x: 0, y: 0, width: 1600, height: 900 } }),
      getCursorScreenPoint: () => ({ x: 800, y: 860 }),
      getDisplayNearestPoint: () => ({ workArea: { x: 0, y: 0, width: 1600, height: 900 } }),
    },
  };
  openBarChat({ ...input, prewarm: true });
  const win = windows.get("quick-chat");
  assert.equal(win.isVisible(), false);
  win.webContents.ipc.emit("dodaios:bar-ready");
  assert.equal(win.isVisible(), false, "prewarmed window must stay hidden until clicked");
  assert.equal(win.throttled, true, "prewarmed window stays throttled in background");
  assert.deepEqual(origins, []);

  // First real click reuses the prewarmed window immediately without reloading.
  const opened = openBarChat({ ...input, anchor: { x: 300, y: 860, width: 160, height: 32 } });
  assert.equal(opened.already_open, true);
  assert.equal(win.isVisible(), true);
  assert.equal(win.focused, true);
  assert.equal(loads.length, 1);
  assert.equal(origins.length, 1);
  win.webContents.ipc.emit("dodaios:bar-painted", {}, origins[0][2]);
  assert.deepEqual(events, [true]);
  win.destroy();
});
