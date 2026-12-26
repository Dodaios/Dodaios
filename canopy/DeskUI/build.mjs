/** Compile an offline presentation from the selected local Dodaios frontend. */
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync, existsSync, mkdirSync, renameSync, realpathSync } from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { editorPlugin } from "./editor/build.mjs";
import { threadParts } from "./thread/source.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.dirname(here);
const absolute = (dir) => dir.replaceAll("\\", "/");
const digest = (value) => createHash("sha256").update(value).digest("hex");
const threadSources = [
  "components/agentchat/ComposerBrainPicker.tsx",
  ...[
    "ThreadPickers",
    "ThreadBranchBar",
    "ThreadOverview",
    "ThreadComposer",
    "ThreadHeader",
    "ThreadTimeline",
  ].map((name) => "components/agentic/threads/" + name + ".tsx"),
];
function expect(condition, message) {
  if (!condition) throw new Error(message);
}
function catalog(src) {
  const sources = {};
  const labels = [
    "code_editor",
    "ide_projects",
    "ide_threads",
    "sidebar",
    "nav",
    "common",
    "quick_switch",
    "topbar",
    "ide_side_panel",
    "ide_terminal",
    "agent_chat",
    "thread_turn",
    "work_trace",
    "chats_view",
    "thread_header",
    "thread_composer",
    "dictation",
  ];
  for (const lang of ["de", "en", "es", "pt", "zh"]) {
    const data = JSON.parse(readFileSync(path.join(src, "i18n/locales", lang + ".json"), "utf8"));
    sources[lang] = Object.fromEntries(
      labels.filter((key) => data[key]).map((key) => [key, data[key]]),
    );
    for (const key of ["code_editor", "ide_threads", "sidebar", "topbar"])
      expect(data[key], "Missing desktop language group " + lang + "/" + key);
  }
  return sources;
}

// Each real React view is allowlisted. Runtime stores, host capabilities and
// lazy dialogs remain outside the graph, including on an upstream update.
const surfaces = new Set([
  "components/layout/TopBar",
  "components/layout/Sidebar",
  "components/layout/SidebarHead",
  "components/layout/SectionNavButtons",
  "components/layout/WindowControls",
  "components/layout/AssistantRow",
  "components/layout/railStyles",
  "components/layout/CodingModeBadge",
  "components/layout/ReadAloudBadge",
  "components/ui/badge",
  "components/icons/sectionIcons",
  "components/agentic/sidePanel/IdeSidePanelToggle",
  "components/agentic/sidePanel/explorer/FileTypeIcon",
  "components/agentic/threads/ThreadTerminalToggle",
  "components/agentic/threads/threadTreeParts",
  "components/agentic/threads/ThreadDiff",
  "components/agentic/threads/composerPlaceholder",
  "components/agentic/AgentMark",
  "components/agentchat/DictationButton",
  "lib/voiceInputLevel",
  "lib/dictationLevel",
  "lib/utils",
  "index.css",
]);
function hostPath(src, requested) {
  const initial = path.join(src, requested);
  for (const ext of ["", ".tsx", ".ts", ".js", ".css"]) {
    const file = initial + ext;
    if (existsSync(file)) return file;
  }
  throw new Error("Missing host component " + requested);
}
function providers(frontend, local) {
  const src = path.join(frontend, "src");
  return {
    name: "desktop-surfaces",
    setup(builder) {
      // The live caption warms up IDE tabs on focus. A display has no tabs
      // to preload. Keep their controllers out of the offline import graph.
      builder.onResolve({ filter: /^\.\/sidePanelTabs$/ }, (args) => {
        if (
          args.kind === "dynamic-import" &&
          path.resolve(args.importer) ===
            path.join(src, "components/agentic/sidePanel/IdeSidePanelToggle.tsx")
        )
          return { path: path.join(here, "adapter.tsx") };
      });
      builder.onResolve({ filter: /^canopy:language$/ }, () => ({
        path: "language",
        namespace: "local-i18n",
      }));
      builder.onLoad({ filter: /.*/, namespace: "local-i18n" }, () => ({
        contents: JSON.stringify(catalog(src)),
        loader: "json",
      }));
      builder.onLoad({ filter: /[\\/]layout[\\/]WindowControls\.tsx$/ }, (args) => {
        const code = readFileSync(args.path, "utf8");
        const start = code.indexOf("const CAPTION_BUTTON =");
        expect(
          start > 0 && code.includes("export function WindowControls"),
          "Review window caption source",
        );
        const widget = [
          'import { Copy, Minus, Square, X } from "lucide-react";',
          'import { useT } from "@/i18n";',
          'import { cn } from "@/lib/utils";',
          'export function useDesktopChrome(){return {frameless:true,controls:"trailing",maximized:false,command:()=>undefined}}',
          code.slice(start),
        ];
        return { contents: widget.join("\n"), loader: "tsx", resolveDir: path.dirname(args.path) };
      });
      builder.onResolve({ filter: /^@\// }, (args) => {
        const target = args.path.substring(2);
        if (target === "i18n") return { path: path.join(here, "i18n.tsx") };
        if (/^assets\/(agents|providers)\/[\w-]+\.svg\?url$/.test(target))
          return { path: hostPath(src, target.split("?")[0]) };
        if (surfaces.has(target)) return { path: hostPath(src, target) };
        return { path: path.join(here, "adapter.tsx") };
      });
      builder.onLoad({ filter: /[\\/]src[\\/]index\.css$/ }, async (args) => {
        if (path.resolve(args.path) !== path.join(src, "index.css")) return;
        const config = local("tailwindcss/loadConfig")(path.join(frontend, "tailwind.config.ts"));
        config.content = [
          absolute(here) + "/**/*.{tsx,ts,mjs}",
          ...threadSources
            .filter((f) => existsSync(path.join(src, f)))
            .map((f) => absolute(hostPath(src, f))),
          ...[...surfaces].filter((f) => !f.endsWith(".css")).map((f) => absolute(hostPath(src, f))),
          ...[
            "components/agentic/editor/CodeEditorStage.tsx",
            "components/agentic/threads/ThreadComposer.tsx",
            "components/agentic/threads/ThreadHeader.tsx",
            "components/agentic/threads/ThreadTimeline.tsx",
            "components/agentic/threads/ThreadTree.tsx",
            "components/agentic/sidePanel/IdeSidePanelContent.tsx",
            "components/agentic/sidePanel/explorer/ExplorerPanel.tsx",
            "components/agentic/threads/ThreadTerminalDrawer.tsx",
          ].map((f) => absolute(hostPath(src, f))),
        ];
        const source = readFileSync(args.path, "utf8");
        const result = await local("postcss")([
          local("tailwindcss")(config),
          local("autoprefixer"),
        ]).process(source, { from: args.path, map: false });
        return { contents: result.css, loader: "css", resolveDir: src };
      });
    },
  };
}

export async function build(frontend) {
  frontend = realpathSync(frontend);
  const local = createRequire(path.join(frontend, "package.json"));
  const esbuild = local("esbuild");
  const result = await esbuild.build({
    absWorkingDir: here,
    entryPoints: ["Desk.tsx"],
    outdir: path.join(root, "Intermediate", "DeskUI"),
    bundle: true,
    metafile: true,
    write: false,
    format: "iife",
    platform: "browser",
    minify: true,
    charset: "utf8",
    legalComments: "inline",
    treeShaking: true,
    target: "chrome130",
    jsx: "automatic",
    define: { "process.env.NODE_ENV": JSON.stringify("production"), "import.meta.env.DEV": "false" },
    nodePaths: [path.join(frontend, "node_modules")],
    loader: { ".ttf": "dataurl", ".woff2": "dataurl", ".woff": "dataurl", ".svg": "dataurl" },
    plugins: [editorPlugin(frontend), threadParts(frontend), providers(frontend, local)],
  });
  const emitted = (ending) => result.outputFiles.find((f) => f.path.endsWith(ending))?.text?.trim();
  const js = emitted(".js"),
    css = emitted(".css");
  expect(
    js && css && result.outputFiles.length === 2,
    "An isolated desktop must have just a script and a stylesheet",
  );
  expect(!/<\/script/i.test(js) && !/<\/style/i.test(css), "Unsafe inline document");
  const active =
    /\b(?:eval|fetch|import)\s*\(|\bnew\s+(?:Worker|Function|WebSocket|XMLHttpRequest)\s*\(/.exec(js);
  if (active)
    throw new Error(
      "Unexpected active runtime in the offline graph " +
        js.slice(active.index - 80, active.index + 99),
    );
  const inputs = Object.keys(result.metafile.inputs);
  const symbolFont = readFileSync(
    path.join(
      frontend,
      "node_modules/monaco-editor/esm/vs/base/browser/ui/codicons/codicon/codicon.ttf",
    ),
  );
  expect(
    css.includes("data:font/ttf;base64," + symbolFont.toString("base64")),
    "Missing inline Monaco comparison font",
  );
  const host = inputs
    .map(absolute)
    .filter((f) => f.includes("/frontend/src/"))
    .map((f) => f.split("/frontend/src/").pop())
    .sort();
  for (const file of [
    "components/layout/TopBar.tsx",
    "components/layout/Sidebar.tsx",
    "components/layout/SidebarHead.tsx",
    "components/agentic/AgentMark.tsx",
    "components/agentic/sidePanel/explorer/FileTypeIcon.tsx",
  ]) {
    expect(host.includes(file), "Unlinked desktop surface " + file);
  }
  expect(
    !host.some((s) =>
      /^(?:store\/|views\/|api\/|components\/agentic\/sidePanel\/sidePanelTabs\.)/.test(s),
    ),
    "An active host provider entered the offline graph",
  );
  const hash = createHash("sha256").update(js).digest("base64");
  const policy =
    "default-src 'none'; script-src 'sha256-" +
    hash +
    "'; style-src 'unsafe-inline'; font-src data:; img-src data:; connect-src 'none'; frame-src 'none'; object-src 'none'; worker-src 'none'; base-uri 'none'; form-action 'none'";
  const html =
    '<!doctype html><html class="dark" lang="en"><head><meta charset="utf-8">' +
    '<meta http-equiv="Content-Security-Policy" content="' +
    policy +
    '">' +
    '<meta name="color-scheme" content="dark"><title>Canopy</title><style>' +
    css +
    '</style></head><body><div id="desk"></div><div id="canopy-pulse"></div><script>' +
    js +
    "</script></body></html>";
  expect(
    !/\b(?:[a-z]:[\\/]|file:\/{2,3})users[\\/]/i.test(html),
    "Private build root in the generated document",
  );
  const checked = [
    ...host,
    ...threadSources.filter((f) => existsSync(path.join(frontend, "src", f))),
    "components/agentic/editor/CodeEditorStage.tsx",
    "components/agentic/editor/monacoRuntime.ts",
    "components/agentic/threads/ThreadTimeline.tsx",
    "components/agentic/threads/ThreadHeader.tsx",
    "components/agentic/threads/ThreadComposer.tsx",
  ];
  const stats = {
    sha256: digest(html),
    bytes: Buffer.byteLength(html),
    cssBytes: Buffer.byteLength(css),
    symbolFontSha256: digest(symbolFont),
    jsBytes: Buffer.byteLength(js),
    originalFiles: Object.fromEntries(
      [...new Set(checked)].map((file) => [
        file,
        digest(readFileSync(path.join(frontend, "src", file))),
      ]),
    ),
  };
  return { html, stats };
}

if (path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const frontend = process.argv[2] || process.env.DODAIOS_FRONTEND ||
    path.resolve(root, "../dodaios/ui/web/frontend");
  const out = process.argv[3] || path.join(root, "Content", "Studio", "Desk.html");
  const { html, stats } = await build(frontend);
  mkdirSync(path.dirname(out), { recursive: true });
  const tmp = out + "." + process.pid + ".tmp";
  writeFileSync(tmp, html, { encoding: "utf8", flag: "wx" });
  renameSync(tmp, out);
  if (process.argv[4])
    writeFileSync(process.argv[4], JSON.stringify(stats, null, 2) + "\n", { flag: "wx" });
  console.log(
    "Compiled offline desktop",
    stats.bytes,
    "bytes from",
    Object.keys(stats.originalFiles).length,
    "host sources",
    stats.sha256,
  );
}
