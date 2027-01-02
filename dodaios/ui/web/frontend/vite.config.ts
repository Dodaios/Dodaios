/// <reference types="vitest/config" />
import fs from "node:fs";
import zlib from "node:zlib";
import { defineConfig, normalizePath } from "vite";
import type { Plugin, Rollup } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";

import { missingNameGate } from "./vite-plugins/missingNameGate";
import { safePublication } from "./vite-plugins/safePublication";
import { thirdPartyNotices } from "./vite-plugins/thirdPartyNotices";
import { whiteboardAssets } from "./vite-plugins/whiteboardAssets";
import {
  classifyLocaleNamespace,
  type LocalePartition,
} from "./src/i18n/localePartitions";
import {
  extractSettingsSearchIndex,
  type SettingsSearchIndex,
  type SettingsSearchLanguage,
} from "./src/views/settings/settingsSearchKeys";

const notices = thirdPartyNotices(__dirname);

const MATERIAL_ICON_ROUTE = "/assets/material-file-icons";
const materialIconSource = path.resolve(
  __dirname,
  "node_modules/material-icon-theme/icons",
);

/**
 * Keep the complete icon theme out of the Agentic IDE JavaScript chunk.
 * Development serves the pinned package directly; production copies the same
 * MIT-licensed SVGs beside the static assets for offline desktop use.
 */
function materialIconAssets(): Plugin {
  let outputDirectory = "";

  return {
    name: "material-file-icon-assets",
    configResolved(config) {
      outputDirectory = path.resolve(config.root, config.build.outDir);
    },
    configureServer(server) {
      server.middlewares.use(MATERIAL_ICON_ROUTE, (request, response, next) => {
        let requestedFile = "";
        try {
          requestedFile = decodeURIComponent(request.url ?? "")
            .split("?", 1)[0]
            .replace(/^\/+/, "");
        } catch {
          next();
          return;
        }
        if (!/^[a-zA-Z0-9_.-]+\.svg$/.test(requestedFile)) {
          next();
          return;
        }

        const sourceFile = path.resolve(materialIconSource, requestedFile);
        if (
          path.dirname(sourceFile) !== materialIconSource ||
          !fs.existsSync(sourceFile)
        ) {
          next();
          return;
        }

        response.setHeader("Content-Type", "image/svg+xml");
        response.setHeader("Cache-Control", "public, max-age=3600");
        fs.createReadStream(sourceFile).pipe(response);
      });
    },
    writeBundle() {
      fs.cpSync(
        materialIconSource,
        path.join(outputDirectory, "assets", "material-file-icons"),
        { recursive: true },
      );
    },
  };
}

const MOBILE_STRINGS_ID = "virtual:mobile-strings";
const MOBILE_LANGUAGES = ["en", "de", "es", "pt", "zh"] as const;

/**
 * The phone companion's strings, inlined from the `mobile.app` namespace of
 * every locale file. The phone bundle must share NO module with the desktop
 * entry (a shared module becomes a common chunk and changes how the desktop
 * starts), so it cannot import the locale JSON; this hands it the one
 * namespace it needs instead.
 */
function mobileStrings(): Plugin {
  const resolved = "\0" + MOBILE_STRINGS_ID;
  const localeFile = (lang: string) => path.resolve(__dirname, `src/i18n/locales/${lang}.json`);
  return {
    name: "mobile-strings",
    resolveId(source) {
      return source === MOBILE_STRINGS_ID ? resolved : undefined;
    },
    load(id) {
      if (id !== resolved) return undefined;
      const out: Record<string, unknown> = {};
      for (const lang of MOBILE_LANGUAGES) {
        this.addWatchFile(localeFile(lang));
        const tree = JSON.parse(fs.readFileSync(localeFile(lang), "utf8")) as {
          mobile?: { app?: Record<string, string> };
        };
        out[lang] = tree.mobile?.app ?? {};
      }
      return `export default ${JSON.stringify(out)};`;
    },
  };
}

const LOCALE_PARTITION_PREFIX = "virtual:i18n-partition/";
const LOCALE_PARTITION_RE = /^(core|ide|settings|extensions|workspace|misc)\/(en|de|es|pt|zh)$/;

/**
 * Slice `src/i18n/locales/<lang>.json` into a slim startup `core` partition
 * (~62 KB EN / ~70 KB DE) plus topic-scoped lazy partitions so the full ~500 KB
 * locale dictionaries never block initial JS parsing or React mount.
 *
 * The JSON files on disk remain the single authoritative source of truth for
 * all parity tests and translation tooling. Under Vitest (unless explicitly
 * testing split loading), `core` exposes the full catalog so synchronous
 * component tests keep resolving every view string without awaiting a chunk.
 */
function localeSplitter(): Plugin {
  const cache = new Map<string, { mtimeMs: number; data: Record<string, unknown> }>();

  const readLocale = (lang: string): Record<string, unknown> => {
    const filePath = path.resolve(__dirname, `src/i18n/locales/${lang}.json`);
    const stat = fs.statSync(filePath);
    const hit = cache.get(filePath);
    if (hit && hit.mtimeMs === stat.mtimeMs) return hit.data;
    const data = JSON.parse(fs.readFileSync(filePath, "utf8")) as Record<string, unknown>;
    cache.set(filePath, { mtimeMs: stat.mtimeMs, data });
    return data;
  };

  return {
    name: "dodaios-locale-splitter",
    resolveId(source) {
      if (!source.startsWith(LOCALE_PARTITION_PREFIX)) return undefined;
      const rest = source.slice(LOCALE_PARTITION_PREFIX.length);
      return LOCALE_PARTITION_RE.test(rest) ? `\0${source}` : undefined;
    },
    load(id) {
      if (!id.startsWith(`\0${LOCALE_PARTITION_PREFIX}`)) return undefined;
      const rest = id.slice(LOCALE_PARTITION_PREFIX.length + 1);
      const match = LOCALE_PARTITION_RE.exec(rest);
      if (!match) return undefined;
      const partition = match[1] as LocalePartition;
      const lang = match[2];
      const filePath = path.resolve(__dirname, `src/i18n/locales/${lang}.json`);
      this.addWatchFile(filePath);
      const full = readLocale(lang);

      // Keep synchronous component unit tests working without awaiting chunks,
      // while production builds and dev builds emit the slim split partitions.
      if (
        partition === "core" &&
        process.env.VITEST === "true" &&
        process.env.DODAIOS_TEST_SPLIT_I18N !== "1"
      ) {
        return `export default JSON.parse(${JSON.stringify(JSON.stringify(full))});`;
      }

      const slice: Record<string, unknown> = {};
      for (const [namespace, value] of Object.entries(full)) {
        if (classifyLocaleNamespace(namespace) === partition) {
          slice[namespace] = value;
        }
      }
      return `export default JSON.parse(${JSON.stringify(JSON.stringify(slice))});`;
    },
  };
}

const SETTINGS_SEARCH_PREFIX = "virtual:settings-search-index/";
const SETTINGS_SEARCH_RE = /^(initial|en|de|es|pt|zh)$/;

/**
 * Emit compact per-language Settings search indexes (~45 KB per language
 * instead of bundling ~1.5 MB of full locale JSON catalogs into `settingsSearch`).
 *
 * Production builds include only the compact English index upfront (for instant
 * search and English fallback) and dynamically load the active non-English
 * language index on demand. Under Vitest (unless testing split loading),
 * `initial` includes `en`, `de`, and `es` so synchronous search unit tests
 * continue resolving without awaiting dynamic chunks.
 */
function settingsSearchIndex(): Plugin {
  const cache = new Map<string, { mtimeMs: number; index: SettingsSearchIndex }>();

  const readIndex = (lang: SettingsSearchLanguage): SettingsSearchIndex => {
    const filePath = path.resolve(__dirname, `src/i18n/locales/${lang}.json`);
    const stat = fs.statSync(filePath);
    const hit = cache.get(filePath);
    if (hit && hit.mtimeMs === stat.mtimeMs) return hit.index;
    const full = JSON.parse(fs.readFileSync(filePath, "utf8")) as Record<string, unknown>;
    const index = extractSettingsSearchIndex(full);
    cache.set(filePath, { mtimeMs: stat.mtimeMs, index });
    return index;
  };

  return {
    name: "dodaios-settings-search-index",
    resolveId(source) {
      if (!source.startsWith(SETTINGS_SEARCH_PREFIX)) return undefined;
      const key = source.slice(SETTINGS_SEARCH_PREFIX.length);
      return SETTINGS_SEARCH_RE.test(key) ? `\0${source}` : undefined;
    },
    load(id) {
      if (!id.startsWith(`\0${SETTINGS_SEARCH_PREFIX}`)) return undefined;
      const key = id.slice(SETTINGS_SEARCH_PREFIX.length + 1);
      if (!SETTINGS_SEARCH_RE.test(key)) return undefined;

      if (key === "initial") {
        const langs: SettingsSearchLanguage[] =
          process.env.VITEST === "true" && process.env.DODAIOS_TEST_SPLIT_SETTINGS_SEARCH !== "1"
            ? ["en", "de", "es"]
            : ["en"];
        const initial: Partial<Record<SettingsSearchLanguage, SettingsSearchIndex>> = {};
        for (const lang of langs) {
          this.addWatchFile(path.resolve(__dirname, `src/i18n/locales/${lang}.json`));
          initial[lang] = readIndex(lang);
        }
        return `export default JSON.parse(${JSON.stringify(JSON.stringify(initial))});`;
      }

      const lang = key as SettingsSearchLanguage;
      this.addWatchFile(path.resolve(__dirname, `src/i18n/locales/${lang}.json`));
      const index = readIndex(lang);
      return `export default JSON.parse(${JSON.stringify(JSON.stringify(index))});`;
    },
  };
}

const QUICK_SWITCH_LABELS_ID = "virtual:quick-switch-labels";
const QUICK_SWITCH_LANGUAGES = ["en", "de", "es", "pt", "zh"] as const;

/**
 * Emit only the navigation/surface labels `quickSwitch.ts` searches across
 * every shipped locale (~3 KB total instead of statically importing ~1.55 MB
 * of full `en.json`/`de.json`/`es.json` catalogs into `QuickSwitcher`).
 */
function quickSwitchLabels(): Plugin {
  const resolved = "\0" + QUICK_SWITCH_LABELS_ID;
  return {
    name: "dodaios-quick-switch-labels",
    resolveId(source) {
      return source === QUICK_SWITCH_LABELS_ID ? resolved : undefined;
    },
    load(id) {
      if (id !== resolved) return undefined;
      const trees = QUICK_SWITCH_LANGUAGES.map((lang) => {
        const filePath = path.resolve(__dirname, `src/i18n/locales/${lang}.json`);
        this.addWatchFile(filePath);
        const full = JSON.parse(fs.readFileSync(filePath, "utf8")) as {
          nav?: Record<string, unknown>;
          sidebar?: { surface_voice?: string; surface_chat?: string };
          quick_switch?: Record<string, unknown>;
          trust?: { nav?: string };
        };
        return {
          nav: full.nav ?? {},
          sidebar: {
            surface_voice: full.sidebar?.surface_voice,
            surface_chat: full.sidebar?.surface_chat,
          },
          quick_switch: full.quick_switch ?? {},
          trust: { nav: full.trust?.nav },
        };
      });
      return `export default JSON.parse(${JSON.stringify(JSON.stringify(trees))});`;
    },
  };
}

const COMPRESSIBLE_EXT_RE = /\.(?:js|mjs|css|svg|json)$/i;
const MIN_PRECOMPRESS_BYTES = 1024;

/**
 * Emit pre-compressed `.br` (Brotli) and `.gz` (Gzip) sidecars alongside every
 * compressible static asset >= 1 KB during production builds using Node's
 * built-in `zlib` (zero extra dependencies). The Python web server serves these
 * directly from memory when the client advertises `Accept-Encoding: br`/`gzip`.
 */
function precompressAssets(): Plugin {
  let outputDirectory = "";

  return {
    name: "dodaios-precompress-assets",
    apply: "build",
    enforce: "post",
    configResolved(config) {
      outputDirectory = path.resolve(config.root, config.build.outDir);
    },
    writeBundle(_options, bundle) {
      // Compress the exact final files written to disk AFTER all Vite post-
      // plugins (vite:build-import-analysis, minification, safePublication)
      // have rewritten __VITE_PRELOAD__ and finalized chunk bytes.
      for (const fileName of Object.keys(bundle)) {
        if (!COMPRESSIBLE_EXT_RE.test(fileName)) continue;
        const fullPath = path.join(outputDirectory, fileName);
        if (!fs.existsSync(fullPath)) continue;
        const raw = fs.readFileSync(fullPath);
        if (raw.length < MIN_PRECOMPRESS_BYTES) continue;

        // Quality 8 gives near-max Brotli compression at a fraction of q11 CPU
        // cost; cap huge generated chunks (> 1 MB) at quality 5 for fast builds.
        const brotliQuality = raw.length > 1_048_576 ? 5 : 8;
        const br = zlib.brotliCompressSync(raw, {
          params: {
            [zlib.constants.BROTLI_PARAM_MODE]: zlib.constants.BROTLI_MODE_TEXT,
            [zlib.constants.BROTLI_PARAM_QUALITY]: brotliQuality,
          },
        });
        if (br.length < raw.length) {
          fs.writeFileSync(`${fullPath}.br`, br);
        }

        const gz = zlib.gzipSync(raw, { level: 9 });
        if (gz.length < raw.length) {
          fs.writeFileSync(`${fullPath}.gz`, gz);
        }
      }
    },
  };
}

/**
 * Preload the primary Latin UI font (`Inter Variable`) in the built `index.html`
 * so the browser fetches it in parallel with the entry script instead of waiting
 * for stylesheet parsing and layout.
 */
function optimizeIndexHtml(): Plugin {
  return {
    name: "dodaios-optimize-index-html",
    apply: "build",
    transformIndexHtml: {
      order: "post",
      handler(html, ctx) {
        let out = html;
        const bundle = ctx.bundle;
        if (bundle) {
          // Publish the hashed editor URLs as inert metadata. The IDE can
          // fetch them after paint without evaluating the editor during chat.
          if (ctx.path === "/index.html") {
            // Shared modules may be emitted under a different importer's
            // name. Match their source IDs so the idle hints survive folding.
            const editor = Object.keys(bundle).filter((name) => {
              const chunk = bundle[name];
              return chunk.type === "chunk" && chunk.moduleIds.some((id) =>
                /\/agentic\/(?:editor\/(?:monacoRuntime|textMate|EditorSurface|CodeEditorStage)|sidePanel\/file\/(?:FileEditor|FileTab))\.tsx?$/.test(id),
              );
            });
            if (editor.length) {
              const urls = editor.map((name) => "/" + name).join(" ");
              out = out.replace("</head>", '    <meta name="ide-editor-modules" content="' + urls + '" />\n  </head>');
            }
          }
          const interLatin = Object.keys(bundle).find((name) =>
            /^assets\/inter-latin-wght-normal-[A-Za-z0-9_-]+\.woff2$/.test(name),
          );
          if (interLatin) {
            const preload = `<link rel="preload" as="font" type="font/woff2" crossorigin href="/${interLatin}" />`;
            out = out.replace("</head>", `    ${preload}\n  </head>`);
          }
        }
        return out;
      },
    },
  };
}

/**
 * The lazy parts every desktop start renders, grouped by use. Each group and
 * everything it imports statically (that the entry does not already carry)
 * travels as one file. Rollup's own split made a file per set of importers:
 * a start asked for some 130 of them in a seven-step import waterfall, and
 * the API calls of the start queued behind them for one of the six
 * connections HTTP/1.1 gives a host (measured 2026-12-16, ADR-0049 item 24).
 * A module two groups reach goes to the first. The chat comes first, so a
 * window that shows only the chat does not load the rest of the shell.
 * Views a start does not show stay lazy and split as before.
 */
const START_GROUPS: Record<string, string[]> = {
  "start-chat": [
    "src/components/dodaiosChat/DodaiosChatView.tsx",
    "src/components/home/AssistantPanel.tsx",
    "src/components/home/chatBrowser/ChatBrowserStage.tsx",
  ],
  start: [
    "src/components/EditContextMenu.tsx",
    "src/components/PluginReconnectHost.tsx",
    "src/components/PluginReconnectNotices.tsx",
    "src/components/ZoomIndicator.tsx",
    "src/components/agentic/CloseAgentDialog.tsx",
    "src/components/agentic/IdeHotkeyMenu.tsx",
    "src/components/agentic/threads/ThreadTree.tsx",
    "src/components/designs/DesignLayer.tsx",
    "src/components/layout/UpdateButton.tsx",
    "src/components/nodes/peek/NodePeekHost.tsx",
    "src/components/onboarding/OnboardingGate.tsx",
    "src/components/voice/BrowserRealtimeControl.tsx",
    "src/components/voice/SubscriptionRealtimeTransportBroker.tsx",
  ],
  // Fetched once the start is idle, ahead of a click on a call or a node.
  "start-warm": [
    "src/components/home/CallWindow.tsx",
    "src/components/home/ChatStage.tsx",
    "src/components/nodes/NodeUpkeepBar.tsx",
    "src/components/nodes/peek/NodePeekWindow.tsx",
  ],
};

let startGroups: Map<string, string> | undefined;

function groupStartModules({ getModuleIds, getModuleInfo }: Rollup.ManualChunkMeta): Map<string, string> {
  const staticClosure = (roots: string[], skip: Set<string>): string[] => {
    const seen = new Set<string>();
    const todo = roots.slice();
    for (let id = todo.pop(); id !== undefined; id = todo.pop()) {
      if (seen.has(id) || skip.has(id)) continue;
      seen.add(id);
      todo.push(...(getModuleInfo(id)?.importedIds ?? []));
    }
    return Array.from(seen);
  };
  const entries = Array.from(getModuleIds()).filter((id) => getModuleInfo(id)?.isEntry);
  const taken = new Set(staticClosure(entries, new Set()));
  // The desktop entry's own modules are named too. Rollup folds a small
  // chunk into any chunk it may join, the entry included, and a folded
  // module that imports a start group would make the entry load that group
  // eagerly. A named chunk is never a fold target.
  const desktop = normalizePath(path.resolve(__dirname, "index.html"));
  const groups = new Map(staticClosure([desktop], new Set()).map((id) => [id, "index"]));
  for (const [name, files] of Object.entries(START_GROUPS)) {
    const roots = files.map((file) => normalizePath(path.resolve(__dirname, file)));
    const missing = roots.filter((id) => !getModuleInfo(id));
    if (missing.length) throw new Error(`START_GROUPS names files the build does not contain: ${missing.join(", ")}`);
    for (const id of staticClosure(roots, taken)) {
      taken.add(id);
      groups.set(id, name);
    }
  }
  return groups;
}

export default defineConfig({
  plugins: [
    safePublication(__dirname),
    react(),
    localeSplitter(),
    settingsSearchIndex(),
    quickSwitchLabels(),
    materialIconAssets(),
    whiteboardAssets(__dirname),
    missingNameGate(__dirname),
    notices.plugin,
    mobileStrings(),
    precompressAssets(),
    optimizeIndexHtml(),
  ],
  worker: { plugins: () => [notices.workerPlugin()] },
  // The society's figures are binary glTF; Vite serves them as fingerprinted
  // assets (docs/agent-society/character-pipeline.md §4.2).
  assetsInclude: ["**/*.glb"],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  server: {
    port: 5173,
    // The WebView and the native player share one licensed recording.
    fs: {
      allow: [
        __dirname,
        path.resolve(__dirname, "../../../assets/audio"),
        path.resolve(__dirname, "../../../../canopy/Portal/redwood.jpg"),
        path.resolve(__dirname, "../../pets/builtin/dodaios"),
      ],
    },
    proxy: {
      "/api": {
        target: "http://127.0.0.1:47821",
        changeOrigin: true,
      },
      "/ws": {
        target: "ws://127.0.0.1:47821",
        ws: true,
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: "../dist",
    emptyOutDir: true,
    // Never base64-inline font subsets into index.css: small Cyrillic-ext and
    // Vietnamese woff2 files (< 4 KB) used to add 47.3 KB raw / 32.0 KB gzip
    // (40.5% of gzipped CSS!) as incompressible data URIs paid by every user.
    assetsInlineLimit(filePath) {
      if (/\.(?:woff2?|ttf|otf|eot)$/i.test(filePath)) return false;
      return undefined;
    },
    // Two documents: the desktop app and the phone companion (dist/m/index.html,
    // served at /m/). The phone entry imports nothing the desktop entry does,
    // so the desktop's startup chunk is unchanged by its presence.
    rollupOptions: {
      input: {
        index: path.resolve(__dirname, "index.html"),
        mobile: path.resolve(__dirname, "m/index.html"),
      },
      output: {
        // Rollup makes one shared chunk for every distinct set of importers.
        // With some three hundred lazy boundaries that came to 1173 script
        // files, 352 of them under 2 KB, and a start that asked for 280 of
        // them (measured 2026-12-15): each one is a request, a header and a
        // parse of its own. A chunk below this size is folded into a chunk
        // that is loaded in the same situations anyway, when that changes no
        // side effect.
        experimentalMinChunkSize: 24_000,
        // An icon is some 400 bytes, and each one a lazy view used was a
        // file of its own: 68 of the 212 scripts a start still asked for
        // after the fold above. All icons the app uses travel as one file.
        // React gets a file too, so the icons import it from there and not
        // from the entry that imports them (no circular chunk).
        manualChunks(id, meta) {
          if (/[\\/]node_modules[\\/]lucide-react[\\/]/.test(id)) return "icons";
          if (/[\\/]node_modules[\\/](react|react-dom|scheduler)[\\/]/.test(id)) return "react";
          if (id === "\0commonjsHelpers.js") return "react";
          startGroups ??= groupStartModules(meta);
          return startGroups.get(id);
        },
        // Only the modules named above go to a named chunk. Otherwise Rollup
        // adds each one's static imports too, and code of the entry would
        // move into a lazy start file that the entry then imports eagerly.
        onlyExplicitManualChunks: true,
      },
    },
    // No source maps in production builds. They bloat the bundle, expose the
    // full original source, and bake the absolute build path (e.g. a personal
    // C:\Users\... home dir) into the .map files — none of which belongs in the
    // prebuilt dist shipped to the public repo. The Vite dev server keeps its
    // own inline maps, so local debugging is unaffected.
    sourcemap: false,
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test-setup/browserStorage.ts", "./src/test-setup/nodeEditorStrings.ts"],
    sequence: { setupFiles: "list" },
  },
});
