/** Offline component checks. Usage: node DeskUI/thread/check.mjs <frontend> */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";
import { JSDOM } from "jsdom";
import { threadParts } from "./source.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(process.argv[2] || process.env.DODAIOS_FRONTEND || "");
const installed = createRequire(path.join(root, "package.json"));
const element = installed("react").createElement;
const { renderToStaticMarkup } = installed("react-dom/server");
const words = JSON.parse(readFileSync(path.resolve(here, "../../Portal/words.json"), "utf8"));
const read = (file) => readFileSync(path.resolve(root, "src", file), "utf8");

const dictionaries = Object.fromEntries(
  Object.keys(words).map((lang) => {
    const full = JSON.parse(read("i18n/locales/" + lang + ".json"));
    const keys = [
      "ide_threads",
      "thread_turn",
      "ide_side_panel",
      "agent_chat",
      "chats_view",
      "work_trace",
    ];
    return [lang, Object.fromEntries(keys.map((key) => [key, full[key]]))];
  }),
);
const output = await installed("esbuild").build({
  absWorkingDir: here,
  platform: "node",
  bundle: true,
  format: "cjs",
  write: false,
  jsx: "automatic",
  external: ["react", "react/jsx-runtime"],
  nodePaths: [path.join(root, "node_modules")],
  loader: { ".svg": "dataurl" },
  stdin: {
    contents: [
      'import { Surface } from "../adapter";',
      'import { Current } from "../i18n";',
      'import { Thread } from "./Thread";',
      "export function Screen({data,side}) {",
      "return <Current.Provider value={data}><Surface.Provider value={side}><Thread data={data}/></Surface.Provider></Current.Provider>; }",
    ].join("\n"),
    resolveDir: here,
    loader: "tsx",
  },
  plugins: [
    threadParts(root),
    {
      name: "offline-display-test",
      setup(builder) {
        builder.onResolve({ filter: /^canopy:language$/ }, () => ({
          path: "words",
          namespace: "local",
        }));
        builder.onLoad({ filter: /.*/, namespace: "local" }, () => ({
          contents: JSON.stringify(dictionaries),
          loader: "json",
        }));
        builder.onResolve({ filter: /^@\// }, (a) => {
          if (a.path === "@/i18n") return { path: path.resolve(here, "../i18n.tsx") };
          if (a.path === "@/store/events") return { path: path.resolve(here, "../adapter.tsx") };
          return builder.resolve(path.resolve(root, "src", a.path.slice(2)), {
            kind: a.kind,
            resolveDir: root,
          });
        });
      },
    },
  ],
});
const mod = { exports: {} };
runInNewContext(output.outputFiles[0].text, {
  module: mod,
  exports: mod.exports,
  require(name) {
    assert.ok(name === "react" || name === "react/jsx-runtime");
    return installed(name);
  },
});
const runners = [
  ...read("../../../../agent_chat/catalog.py").matchAll(/^\s+runner="([a-z0-9-]+-cli)",/gm),
].map((m) => m[1]);
assert.ok(runners.length > 0);
const edit = {
  name: "loft.cpp",
  start: 0,
  end: 2,
  offset: 120,
  operation: "edit",
  step: 28,
  diff: false,
  snapshot: true,
  lines: ["int n;", "<script>data</script>"],
  paths: ["loft.cpp"],
};
const diff = { ...edit, diff: true, snapshot: false, lines: ["+int n = 1;", "-int n = 2;"] };
let checked = 0;
for (const [lang, labels] of Object.entries(words)) {
  for (const runner of [...new Set(runners), "unlisted"]) {
    for (const state of ["running", "waiting", "done", "error", "cancelled"]) {
      for (const saved of [undefined, edit, diff]) {
        for (const side of ["thread", "center"]) {
          if (side === "center" && saved) continue;
          const data = {
            lang,
            words: labels,
            runner,
            state,
            running: state === "running",
            activity: "writing",
            label: "Studio",
            badge: "EF004D",
            project: "Workshop",
            edit: saved,
            shell: "npm test",
            shellState: "done",
            passed: 2,
            failed: 1,
            files: 1,
            partner: "",
            recent: [
              { phase: "writing", result: "done", stamp: "14:02:06" },
              { phase: "testing", result: "error", stamp: "14:01:53" },
            ],
          };
          const html = renderToStaticMarkup(element(mod.exports.Screen, { data, side }));
          assert.equal(JSDOM.fragment(html).querySelector("script"), null);
          assert.doesNotMatch(
            html,
            /undefined|NaN|data-testid="thread-header-code"|\b(?:ide_threads|thread_turn|work_trace|chats_view|ide_side_panel|agent_chat)\./,
          );
          if (side === "thread" && !saved) {
            assert.match(html, /data-testid="thread-overview"/);
            assert.match(html, /data-testid="thread-overview-files"/);
            assert.doesNotMatch(html, /thread-composer-input/);
          } else {
            assert.match(html, /data-testid="thread-header"/);
            assert.match(html, /data-testid="thread-steps"/);
            assert.match(html, /<textarea[^>]* readonly/i);
            assert.ok(html.includes('data-testid="thread-' + (data.running ? "stop" : "send") + '"'));
            if (saved === diff)
              assert.ok(html.includes("diff-line-add") && html.includes("diff-line-del"));
            if (saved === edit) assert.ok(html.includes("&lt;script&gt;data&lt;/script&gt;"));
            if (!saved) assert.doesNotMatch(html, /loft\.cpp/);
          }
          checked++;
        }
      }
    }
  }
}
console.log("Verified", checked, "read-only thread and overview projections");

// A replay must not remount the input controls or keep the previous
// operator's excerpt when the authorization for this panel disappears.
const dom = new JSDOM("<!DOCTYPE html><div id='fixture'></div>");
const { document } = dom.window;
globalThis.window = dom.window;
globalThis.document = document;
const { createRoot } = installed("react-dom/client");
const { flushSync } = installed("react-dom");
const ui = createRoot(document.getElementById("fixture"));
const locate = (id) => document.querySelector('[data-testid="' + id + '"]');
const render = (saved) =>
  flushSync(() =>
    ui.render(
      element(mod.exports.Screen, {
        side: "thread",
        data: {
          lang: "de",
          words: words.de,
          runner: runners[0],
          state: "running",
          running: true,
          activity: "writing",
          label: "Studio",
          badge: "EF004D",
          project: "Workshop",
          edit: saved,
          shell: "",
          shellState: "",
          recent: [],
          passed: 0,
          failed: 0,
          files: 1,
          partner: "",
        },
      }),
    ),
  );
try {
  render({ ...diff, step: 0 });
  const controls = [
    "thread-composer-input",
    "thread-model-picker",
    "thread-effort-picker",
    "thread-access-picker",
    "dictation-button",
  ];
  const original = controls.map(locate);
  assert.ok(original.every(Boolean));
  for (let step = 1; step <= 28; step++) {
    render({ ...diff, step });
    controls.forEach((name, index) => assert.equal(locate(name), original[index], name + " remounted"));
  }
  assert.ok(document.querySelector(".diff-line-add"));
  render(undefined);
  assert.ok(locate("thread-overview"));
  assert.doesNotMatch(document.body.textContent, /loft\.cpp|int n =/);
  console.log("Controls stable across 28 confirmed replay steps. Revoked code cleared.");
} finally {
  ui.unmount();
  dom.window.close();
  delete globalThis.window;
  delete globalThis.document;
}
