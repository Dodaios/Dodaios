import test from "node:test";
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const APP = "http://127.0.0.1:47821";

// Answers every call the shell makes that this test does not look at.
const any = () => new Proxy(function () {}, {
  get: (_target, key) => (key === Symbol.toPrimitive ? () => 0 : any()), apply: () => any(),
});
const loose = (object) => new Proxy(object, { get: (t, key) => (key in t ? t[key] : any()) });

test("a detached window and the bar chat keep outside pages out of the preload bridge", () => {
  const opened = [], made = [];
  const app = Object.assign(new EventEmitter(), { whenReady: () => new Promise(() => {}), commandLine: any() });
  class BrowserWindow extends EventEmitter {
    constructor() {
      super();
      const contents = Object.assign(new EventEmitter(), {
        ipc: new EventEmitter(), getURL: () => "", isDestroyed: () => false,
        setWindowOpenHandler(handler) { contents.openHandler = handler; },
      });
      this.webContents = loose(contents);
      Object.assign(this, { isDestroyed: () => false, isVisible: () => true, loadURL: () => Promise.resolve() });
      made.push(contents);
      return loose(this);
    }
  }
  const workArea = { x: 0, y: 0, width: 1280, height: 800 };
  const display = () => ({ workArea });
  const electron = {
    app: loose(app), BrowserWindow, BaseWindow: BrowserWindow, WebContentsView: class {}, Menu: any(),
    ipcMain: new EventEmitter(), nativeImage: any(),
    shell: { openExternal: async (url) => { opened.push(url); } },
    screen: Object.assign(new EventEmitter(), {
      getAllDisplays: () => [], getPrimaryDisplay: display, getDisplayMatching: display,
      getCursorScreenPoint: () => ({ x: 0, y: 0 }), getDisplayNearestPoint: display,
    }),
  };
  const Module = require("node:module"), load = Module._load;
  Object.assign(process.env, { DODAIOS_SHELL_TEST_IMPORT_ONLY: "1", DODAIOS_APP_URL: APP });
  Module._load = (request, ...rest) => (request === "electron" ? electron : load(request, ...rest));
  try {
    const { openDetachedWindow } = require("../main.js");
    for (const view of ["call-transcript", "quick-chat"]) {
      opened.length = 0;
      openDetachedWindow(view, view);
      const contents = made.at(-1);
      const stops = (url) => {
        let stopped = false;
        contents.emit("will-navigate", { preventDefault() { stopped = true; } }, url);
        return stopped;
      };
      assert.equal(stops("https://outside.example/page"), true, view);
      assert.equal(stops(`${APP}/?view=chat`), false, view);
      assert.deepEqual(contents.openHandler({ url: "https://outside.example/popup" }), { action: "deny" });
      assert.deepEqual(opened, ["https://outside.example/page", "https://outside.example/popup"]);
    }
  } finally {
    Module._load = load;
  }
});
