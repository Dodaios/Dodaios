/**
 * The Monaco editor engine, set up for the desktop app.
 *
 * Reached only through the lazily imported editor surface, so the engine's
 * several megabytes never load on the app's boot path (AP-26) — only the first
 * time someone opens a file. Everything is bundled locally: no CDN, so the
 * editor works offline.
 *
 * It carries the editor core with all its editing features, syntax
 * highlighting for every language Monaco ships, and the language services for
 * JSON, CSS/SCSS/Less, HTML and TypeScript/JavaScript (completions, hovers,
 * formatting, syntax errors). Each service runs in its own web worker, and a
 * worker only starts when a file of its language opens.
 */
import * as monaco from "monaco-editor/editor/editor.api";
import "monaco-editor/features/register.all";
import "monaco-editor/languages/definitions/register.all";
import "monaco-editor/languages/features/json/register";
import "monaco-editor/languages/features/css/register";
import "monaco-editor/languages/features/html/register";
import { javascriptDefaults, typescriptDefaults, JsxEmit, ModuleKind, ModuleResolutionKind, ScriptTarget } from "monaco-editor/languages/features/typescript/register";
import EditorWorker from "monaco-editor/editor/editor.worker?worker";
import JsonWorker from "monaco-editor/languages/features/json/json.worker?worker";
import CssWorker from "monaco-editor/languages/features/css/css.worker?worker";
import HtmlWorker from "monaco-editor/languages/features/html/html.worker?worker";
import TsWorker from "monaco-editor/languages/features/typescript/ts.worker?worker";

import { setMonaco } from "./editorModels";
import { registerPythonLanguage } from "./pythonLanguage";
import "./editorGutter.css";

// Eagerly import the tiny Monarch definitions for the common languages so syntax
// colors are registered synchronously (TokenizationRegistry.register) instead of
// going through register.all's async LazyTokenizationSupport, which otherwise
// paints untokenized white monochrome text for 1-5 frames on first open.
import * as tsDef from "monaco-editor/languages/definitions/typescript/typescript";
import * as jsDef from "monaco-editor/languages/definitions/javascript/javascript";
import * as pyDef from "monaco-editor/languages/definitions/python/python";
import * as cssDef from "monaco-editor/languages/definitions/css/css";
import * as scssDef from "monaco-editor/languages/definitions/scss/scss";
import * as lessDef from "monaco-editor/languages/definitions/less/less";
import * as htmlDef from "monaco-editor/languages/definitions/html/html";
import * as xmlDef from "monaco-editor/languages/definitions/xml/xml";
import * as mdDef from "monaco-editor/languages/definitions/markdown/markdown";
import * as yamlDef from "monaco-editor/languages/definitions/yaml/yaml";
import * as shDef from "monaco-editor/languages/definitions/shell/shell";
import * as ps1Def from "monaco-editor/languages/definitions/powershell/powershell";
import * as batDef from "monaco-editor/languages/definitions/bat/bat";
import * as sqlDef from "monaco-editor/languages/definitions/sql/sql";
import * as rustDef from "monaco-editor/languages/definitions/rust/rust";
import * as goDef from "monaco-editor/languages/definitions/go/go";
import * as cppDef from "monaco-editor/languages/definitions/cpp/cpp";
import * as csharpDef from "monaco-editor/languages/definitions/csharp/csharp";
import * as javaDef from "monaco-editor/languages/definitions/java/java";
import * as dockerfileDef from "monaco-editor/languages/definitions/dockerfile/dockerfile";
import * as iniDef from "monaco-editor/languages/definitions/ini/ini";
import * as graphqlDef from "monaco-editor/languages/definitions/graphql/graphql";
import { createTokenizationSupport as createJsonTokenization } from "monaco-editor/languages/features/json/tokenization";

declare global {
  interface Window {
    MonacoEnvironment?: { getWorker: (workerId: string, label: string) => Worker };
  }
}

self.MonacoEnvironment = {
  getWorker(_workerId: string, label: string) {
    if (label === "json") return new JsonWorker();
    if (label === "css" || label === "scss" || label === "less") return new CssWorker();
    if (label === "html" || label === "handlebars" || label === "razor") return new HtmlWorker();
    if (label === "typescript" || label === "javascript") return new TsWorker();
    return new EditorWorker();
  },
};

// The editor sees one file at a time, not the project: its imports cannot be
// resolved, so type errors would paint every import red. Syntax errors,
// completions and hovers stay on; the agents and the project's own build
// check the types.
for (const defaults of [typescriptDefaults, javascriptDefaults]) {
  defaults.setDiagnosticsOptions({ noSemanticValidation: true, noSyntaxValidation: false });
  defaults.setCompilerOptions({
    target: ScriptTarget.ESNext,
    module: ModuleKind.ESNext,
    moduleResolution: ModuleResolutionKind.NodeJs,
    jsx: JsxEmit.ReactJSX,
    allowJs: true,
    allowNonTsExtensions: true,
    esModuleInterop: true,
  });
}

setMonaco(monaco);
registerPythonLanguage(monaco);

const EAGER_MONARCH_LANGUAGES: ReadonlyArray<
  readonly [string, { conf: monaco.languages.LanguageConfiguration; language: monaco.languages.IMonarchLanguage }]
> = [
  ["typescript", tsDef],
  ["javascript", jsDef],
  ["python", pyDef],
  ["css", cssDef],
  ["scss", scssDef],
  ["less", lessDef],
  ["html", htmlDef],
  ["xml", xmlDef],
  ["markdown", mdDef],
  ["yaml", yamlDef],
  ["shell", shDef],
  ["powershell", ps1Def],
  ["bat", batDef],
  ["sql", sqlDef],
  ["rust", rustDef],
  ["go", goDef],
  ["c", cppDef],
  ["cpp", cppDef],
  ["csharp", csharpDef],
  ["java", javaDef],
  ["dockerfile", dockerfileDef],
  ["ini", iniDef],
  ["graphql", graphqlDef],
];

for (const [id, def] of EAGER_MONARCH_LANGUAGES) {
  monaco.languages.setMonarchTokensProvider(id, def.language);
  monaco.languages.setLanguageConfiguration(id, def.conf);
}
monaco.languages.setTokensProvider("json", createJsonTokenization(true));

/**
 * Synchronously tokenize lines up to and around the visible target line so the
 * very first painted frame of any file already carries full syntax colors.
 */
export function forceTokenizeVisible(
  model: monaco.editor.ITextModel | null | undefined,
  targetLine = 1,
  bufferLines = 140,
): void {
  if (!model || model.isDisposed()) return;
  const lineCount = model.getLineCount();
  if (lineCount <= 0) return;
  // Cap synchronous tokenization on huge files so opening line 50,000 never stalls the UI thread.
  const endLine = Math.min(lineCount, Math.min(Math.max(200, targetLine + bufferLines), 4000));
  const tokenization = (model as unknown as { tokenization?: { forceTokenization?: (line: number) => void } }).tokenization;
  tokenization?.forceTokenization?.(endLine);
}

let probe: CanvasRenderingContext2D | null | undefined;

/** A theme token (`--background: 0 0% 100%`) as the `#rrggbb[aa]` Monaco needs. */
function tokenHex(name: string, fallback: string): string {
  const raw = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  if (!raw) return fallback;
  if (probe === undefined) probe = document.createElement("canvas").getContext("2d");
  if (!probe) return fallback;
  // The canvas normalises any CSS colour; an unparseable one keeps the reset.
  probe.fillStyle = fallback;
  probe.fillStyle = /^[\d.]+(deg)?\s/.test(raw) ? `hsl(${raw})` : raw;
  const value = String(probe.fillStyle);
  if (value.startsWith("#")) return value;
  const parts = value.match(/[\d.]+/g)?.map(Number) ?? [];
  if (parts.length < 3) return fallback;
  const [red, green, blue, alpha = 1] = parts;
  return `#${[red, green, blue, Math.round(alpha * 255)].map((part) => part.toString(16).padStart(2, "0")).join("")}`;
}

let appliedTheme = "";

/**
 * Re-read the app's colour tokens into the editor theme (light or dark).
 *
 * Every editor on screen asks for this when the app's theme changes, and a
 * theme change repaints all of them, so only the first call per change acts.
 */
export function applyTheme(dark: boolean): void {
  const background = tokenHex("--background", dark ? "#171717" : "#ffffff");
  const foreground = tokenHex("--foreground", dark ? "#e5e5e5" : "#171717");
  const muted = tokenHex("--muted-foreground", dark ? "#a3a3a3" : "#737373");
  const border = tokenHex("--border", dark ? "#2e2e2e" : "#e5e5e5");
  const lift = tokenHex("--secondary", dark ? "#262626" : "#f5f5f5");
  const popover = tokenHex("--popover", background);
  // The same thumb colours as the app's own scrollbars (index.css), so the
  // editor's bars and the diff overview's viewport box read as one family.
  const thumb = tokenHex("--border-strong", dark ? "#404040" : "#bdbdbd");
  const signature = [dark, background, foreground, muted, border, lift, popover, thumb].join("|");
  if (signature === appliedTheme) return;
  appliedTheme = signature;
  monaco.editor.defineTheme("jarvis", {
    base: dark ? "vs-dark" : "vs",
    inherit: true,
    rules: [],
    colors: {
      "editor.background": background,
      "editor.foreground": foreground,
      "editorGutter.background": background,
      "minimap.background": background,
      "editorLineNumber.foreground": `${muted.slice(0, 7)}99`,
      "editorLineNumber.activeForeground": foreground,
      "editor.lineHighlightBackground": `${lift.slice(0, 7)}aa`,
      "editor.lineHighlightBorder": "#00000000",
      "editorIndentGuide.background1": border,
      "editorWidget.background": popover,
      "editorWidget.border": border,
      "editorSuggestWidget.background": popover,
      "editorSuggestWidget.border": border,
      "editorHoverWidget.background": popover,
      "editorHoverWidget.border": border,
      "input.background": lift,
      "input.border": border,
      "focusBorder": border,
      "scrollbar.shadow": "#00000000",
      "scrollbarSlider.background": thumb.slice(0, 7),
      "scrollbarSlider.hoverBackground": `${muted.slice(0, 7)}aa`,
      "scrollbarSlider.activeBackground": `${muted.slice(0, 7)}dd`,
      "diffEditor.border": border,
    },
  });
  monaco.editor.setTheme("jarvis");
}

// Define and activate the app theme immediately on chunk load so Monaco never paints
// a single frame with its built-in light `vs` (#ffffff) default theme.
if (typeof document !== "undefined") {
  applyTheme(document.documentElement.classList.contains("dark"));
}

export const EDITOR_OPTIONS: monaco.editor.IEditorOptions & monaco.editor.IGlobalEditorOptions = {
  automaticLayout: true,
  fontFamily: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
  fontSize: 13,
  lineHeight: 20,
  minimap: { enabled: true, renderCharacters: false, maxColumn: 100 },
  stickyScroll: { enabled: true },
  bracketPairColorization: { enabled: true },
  guides: { bracketPairs: "active", indentation: true },
  smoothScrolling: true,
  // Thin bars like the rest of the app instead of Monaco's 14 px gutters.
  scrollbar: { verticalScrollbarSize: 10, horizontalScrollbarSize: 10, useShadows: false },
  cursorSmoothCaretAnimation: "on",
  renderWhitespace: "selection",
  // Long lines wrap at the editor's edge instead of running off-screen.
  wordWrap: "on",
  scrollBeyondLastLine: false,
  padding: { top: 8, bottom: 8 },
  // Hovers and the suggest list may overflow the editor's box instead of
  // being clipped by the stage around it.
  fixedOverflowWidgets: true,
  // The app has no browser zoom, and Ctrl+wheel belongs to the app zoom.
  mouseWheelZoom: false,
  // The find widget floats over the text instead of pushing it down.
  find: { addExtraSpaceOnTop: false, seedSearchStringFromSelection: "selection" },
};

export { monaco };
