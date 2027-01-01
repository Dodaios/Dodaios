// Run after the production bundle. The profile, server and browser cache are disposable.
// Report timings, but assert on frame contents and dependency ordering, never the host's speed.
"use strict";

const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { finishSetUp, playwright } = require("./desktop_start.cjs");

async function check(page, port) {
  let release;
  const blocked = new Promise(resolve => { release = resolve; });
  await page.route(/\/assets\/FileEditor-[\w-]+\.js$/, async route => {
    await blocked;
    await route.continue();
  });
  await page.addInitScript(() => {
    localStorage.setItem("jarvis.theme", "dark");
    // Start at dispatch, before React can replace the file. Keep the first frame
    // of each renderer, including unstyled text nodes and incomplete layouts.
    function capture() {
      const start = performance.now();
      const frames = window.framesForClick = {};
      function read() {
        if (frames !== window.framesForClick) return;
        for (const [name, selector] of [["preview", "[data-testid=side-file-preview]"], ["editor", ".view-lines"]]) {
          const surface = document.querySelector("[data-testid=side-file-body] " + selector);
          if (frames[name] || !surface?.checkVisibility({ checkVisibilityCSS: true, checkOpacity: true })) continue;
          const rows = Array.from(surface.querySelectorAll("[data-n], .view-line"));
          if (!rows.some(row => row.textContent.trim())) continue;
          const colors = {};
          for (const row of rows) {
            for (const span of row.querySelectorAll("span")) {
              if (!span.childElementCount) colors[span.textContent.replaceAll("\u00a0", " ").trim()] = getComputedStyle(span).color;
            }
          }
          frames[name] = { ms: Math.round(performance.now() - start), first: rows[0].innerText, colors };
        }
        if (!frames.editor) requestAnimationFrame(read);
      }
      requestAnimationFrame(read);
    }
    document.addEventListener("click", event => {
      if (event.target.closest("a[data-file-path]")) capture();
    }, true);
    window.captureTheme = theme => {
      window.framesForClick = {};
      const root = document.documentElement;
      const observer = new MutationObserver(() => {
        if (root.classList.contains("dark") !== (theme === "dark")) return;
        observer.disconnect();
        capture();
      });
      observer.observe(root, { attributeFilter: ["class"] });
      window.dispatchEvent(new CustomEvent("jarvis:theme-changed", { detail: { theme } }));
    };
  });
  await page.goto("http://127.0.0.1:" + port, { waitUntil: "domcontentloaded" });
  const link = name => page.locator('a[data-file-path="' + name + '"]').first();
  await page.getByText("Reading source files", { exact: true }).first().click();
  async function frame(name, text, expected) {
    const handle = await page.waitForFunction(key => window.framesForClick?.[key], name);
    const { ms, first, colors } = await handle.jsonValue();
    console.log(name, ms + " ms", first);
    assert.equal(first.replaceAll("\u00a0", " "), text);
    for (const [token, color] of Object.entries(expected)) assert.equal(colors[token], color, token);
  }
  const ts = { export: "rgb(197, 134, 192)", greet: "rgb(220, 220, 170)", "across lines */": "rgb(106, 153, 85)" };
  try {
    await link("greeting.ts").click();
    await frame("preview", "// Welcome a reader", ts);
  } finally {
    release();
  }
  await frame("editor", "// Welcome a reader", ts);
  await link("hello.py").click();
  await frame("editor", "# Report a total", { def: "rgb(86, 156, 214)", total: "rgb(220, 220, 170)" });
  await link("greeting.ts").click();
  await frame("editor", "// Welcome a reader", ts);
  await page.evaluate(() => window.captureTheme("light"));
  await frame("editor", "// Welcome a reader", {
    export: "rgb(175, 0, 219)", greet: "rgb(121, 94, 38)", count: "rgb(0, 112, 193)",
  });
  await page.evaluate(() => window.captureTheme("dark"));
  await frame("editor", "// Welcome a reader", ts);
  await link("plain.unknown").click();
  await frame("editor", "plain text", {});
  await page.getByText("Deep link", { exact: true }).click();
  await frame("editor", "Inside a comment", {
    "Inside a comment": "rgb(106, 153, 85)", "Target line 25000": "rgb(106, 153, 85)",
  });
  await link("large.ts").click();
  await frame("editor", "/* A note", { "Inside a comment": "rgb(106, 153, 85)" });
}

async function main() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "dodaios-editor-"));
  const python = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");
  let browser;
  try {
    execFileSync(python, ["-m", "scripts.bench.seed_desktop_profile", root, "--editor"], {
      cwd: path.resolve(__dirname, "../.."), windowsHide: true,
    });
    await finishSetUp(root, { python }, async port => {
      browser = await playwright().chromium.launch({ executablePath: process.env.CHROMIUM });
      const page = await browser.newPage({ viewport: { width: 1800, height: 900 } });
      await check(page, port);
    });
  } finally {
    await browser?.close();
    fs.rmSync(root, { recursive: true, force: true });
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
