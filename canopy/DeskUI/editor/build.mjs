/** Offline surfaces drawn from the actual desktop editor at build time.
 *
 * The desktop stage manages disks, shortcuts and terminal actions. The studio
 * needs its JSX, theme and language tables only. Select the controlled nodes
 * from the TypeScript tree, remove every command handler, and fail the build
 * if the expected host structure changes. No host files are modified.
 */

import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";

function required(value, label) {
  if (!value) throw new Error("Missing Dodaios editor source " + label);
  return value;
}

function source(ts, file) {
  const tree = ts.createSourceFile(file, readFileSync(file, "utf8"), ts.ScriptTarget.Latest, true);
  if (tree.parseDiagnostics?.length)
    throw new Error("Invalid desktop syntax in " + path.basename(file));
  return tree;
}

function matching(ts, node, accepts) {
  const result = [];
  function visit(value) {
    if (accepts(value)) result.push(value);
    ts.forEachChild(value, visit);
  }
  visit(node);
  return result;
}

function one(ts, node, accepts, name) {
  const elements = matching(ts, node, accepts);
  if (elements.length !== 1)
    throw new Error("Expected one " + name + " in " + path.basename(node.getSourceFile().fileName));
  return elements[0];
}

function namedFunction(ts, tree, name) {
  return one(ts, tree, (n) => ts.isFunctionDeclaration(n) && n.name?.text === name, name);
}

function hasAttribute(ts, node, name, value) {
  if (!ts.isJsxElement(node)) return false;
  return node.openingElement.attributes.properties.some(
    (a) =>
      ts.isJsxAttribute(a) &&
      a.name.text === name &&
      a.initializer &&
      ts.isStringLiteral(a.initializer) &&
      a.initializer.text === value,
  );
}

function tagged(ts, tree, tag) {
  return one(ts, tree, (n) => hasAttribute(ts, n, "data-testid", tag), tag);
}

function declaration(ts, tree, key) {
  const value = one(ts, tree, (n) => ts.isVariableDeclaration(n) && n.name.getText() === key, key);
  return required(value.initializer, key).getText();
}

function visual(ts, tree, node) {
  const transform = ts.transform(node, [
    (context) => {
      const strip = (child) => {
        if (ts.isJsxSpreadAttribute(child))
          throw new Error("Review new spread attributes on the editor surface");
        if (
          ts.isJsxAttribute(child) &&
          /^(?:on[A-Z]|ref$|draggable$|tabIndex$|dangerouslySetInnerHTML$)/.test(child.name.text)
        )
          return;
        if (ts.isJsxElement(child) && child.openingElement.tagName.getText(tree) === "ThreadPopover")
          return;
        return ts.visitEachChild(child, strip, context);
      };
      return (child) => ts.visitNode(child, strip);
    },
  ]);
  try {
    return ts
      .createPrinter({ removeComments: true })
      .printNode(ts.EmitHint.Unspecified, transform.transformed[0], tree);
  } finally {
    transform.dispose();
  }
}

// Retain the desktop's actual status slots, including its locale formatting.
// The observer cannot infer missing metadata from a patch or a clipped file.
function statusSource(ts, tree, statusBar) {
  const bar = tagged(ts, statusBar, "code-editor-status");
  const span = (key) =>
    one(
      ts,
      bar,
      (n) =>
        ts.isJsxElement(n) &&
        n.openingElement.tagName.getText(tree) === "span" &&
        n.getText(tree).includes(key),
      key,
    );
  const state = span("code_editor.status.saved");
  const jsx = (node) => visual(ts, tree, node);
  return [
    jsx(bar.openingElement),
    jsx(state.openingElement),
    '{saved ? t("code_editor.status.saved") : notice}',
    jsx(state.closingElement),
    "{cursor.line > 0 && (" + jsx(span("code_editor.status.position")) + ")}",
    "{cursor.tabSize != null && (" + jsx(span("cursor.insertSpaces")) + ")}",
    "{file.encoding && (" + jsx(tagged(ts, bar, "code-editor-encoding")) + ")}",
    "{file.eol && (" + jsx(tagged(ts, bar, "code-editor-eol")) + ")}",
    jsx(span("cursor.language")),
    jsx(bar.closingElement),
  ].join("\n");
}

function frameSource(ts, folder) {
  const tree = source(ts, path.join(folder, "CodeEditorStage.tsx"));
  const group = tagged(ts, tree, "code-editor-group");
  const crumbs = one(
    ts,
    group,
    (n) => ts.isJsxElement(n) && n.openingElement.tagName.getText(tree) === "nav",
    "editor breadcrumbs",
  );
  const actions = required(crumbs.parent, "file actions");
  if (!ts.isJsxElement(actions) || actions.parent !== group)
    throw new Error("Desktop file actions changed");
  const toolbar = tagged(ts, group, "code-editor-tabbar");
  const statusBar = namedFunction(ts, tree, "StatusBar");
  // Only render active, already verified documents. A diff comes from the
  // verified tool receipt rather than an implicit comparison against HEAD.
  return [
    'import {ChevronRight, Code2, Columns2, Columns3, Eye, ExternalLink, FileDiff, FileText, SquareArrowOutUpRight, SquareTerminal, X} from "lucide-react";',
    'import {fill, useT} from "@/i18n";',
    'import {cn} from "@/lib/utils";',
    'import {FileTypeIcon} from "@/components/agentic/sidePanel/explorer/FileTypeIcon";',
    'import {renderKindOf} from "./fileKinds";',
    "const baseName = " + declaration(ts, tree, "baseName") + ";",
    visual(ts, tree, namedFunction(ts, tree, "ActionButton")),
    "export function Frame({edit, changes, cursor, notice, saved, children}) {",
    "  const t=useT(), marker=-1, dragKey=null, last=true, stagedPane=null;",
    "  const duplicateNames=new Map(), rendered=new Set(), following=new Set();",
    "  const names=[...new Set([edit.name,...edit.paths])].slice(0,8);",
    '  const tabs=names.map((path,i)=>({path,key:i,fileKey:i,mode:!i && edit.diff ? "diff" : "edit"}));',
    "  const shownTab=tabs[0], group={tabs,active:shownTab,focused:true};",
    "  const snapshot=edit.snapshot && !edit.diff;",
    '  const encoding=snapshot && (edit.encoding==="utf8" || edit.encoding==="utf8-bom") && edit.encoding;',
    '  const eol=snapshot && (edit.eol==="lf" ? "\\n" : edit.eol==="crlf" ? "\\r\\n" : null);',
    '  const file={status:"ready",dirty:false,encoding,eol};',
    '  const encodingLabel = x => x==="utf8-bom" ? t("code_editor.encoding_scripts.utf8_bom") : "UTF-8";',
    "  const languageName = x => x;",
    '  const files=tabs.map(()=>file), shownFile=file, segments=shownTab.path.split("/");',
    "  const diffBases=[{label:changes}];",
    "  const statusButton = " + declaration(ts, statusBar, "statusButton") + ";",
    '  return <div data-testid="code-editor" data-path={shownTab.path} className="absolute inset-0 z-20 min-h-0 flex-col bg-background flex">',
    '  <div className="flex min-h-0 flex-1">',
    '  <section data-testid="code-editor-group" className="flex min-h-0 min-w-0 flex-col" style={{flex:"1 1 0%"}}>',
    visual(ts, tree, toolbar),
    visual(ts, tree, actions),
    '  <div className="relative min-h-0 flex-1">{children}</div></section></div>',
    statusSource(ts, tree, statusBar),
    "  </div>;",
    "}",
  ].join("\n");
}

// Reuse Monaco's own extension, file name and human-readable language
// associations. A registration's lazy import and any features are excluded.
function associations(ts, root, key) {
  const tree = source(ts, path.join(root, key, "register.js"));
  return matching(
    ts,
    tree,
    (n) => ts.isCallExpression(n) && n.expression.getText(tree) === "registerLanguage",
  ).map((node) => {
    const literal = node.arguments[0];
    if (!ts.isObjectLiteralExpression(literal))
      throw new Error("Unrecognized language definition " + key);
    const output = {};
    for (const attr of literal.properties) {
      if (!ts.isPropertyAssignment(attr)) continue;
      const field = attr.name.text;
      if (field === "id" && ts.isStringLiteral(attr.initializer)) output.id = attr.initializer.text;
      if (!["extensions", "aliases", "filenames"].includes(field)) continue;
      if (
        !ts.isArrayLiteralExpression(attr.initializer) ||
        !attr.initializer.elements.every(ts.isStringLiteral)
      )
        throw new Error("Invalid language aliases for " + key);
      output[field] = attr.initializer.elements.map((value) => value.text);
    }
    required(output.id, key);
    return output;
  });
}

function runtimeSource(ts, folder, frontend) {
  const host = source(ts, path.join(folder, "monacoRuntime.ts"));
  const models = source(ts, path.join(folder, "editorModels.ts"));
  const definitions = path.join(frontend, "node_modules/monaco-editor/esm/vs/languages/definitions");
  // The slim API entry omits the font face for Monaco's diff symbols.
  // Resolve the host CSS directly so its relative font is bundled offline.
  const codicons = path.join(
    frontend,
    "node_modules/monaco-editor/esm/vs/base/browser/ui/codicons/codicon/codicon.css",
  );
  const imports = [],
    registrations = [];
  for (const node of host.statements) {
    if (!ts.isImportDeclaration(node)) continue;
    const spec = node.moduleSpecifier.text;
    const hit = /^monaco-editor\/languages\/definitions\/([a-z0-9]+)\/[a-z0-9]+$/.exec(spec);
    if (hit) registrations.push(...associations(ts, definitions, hit[1]));
    if (
      hit ||
      spec === "monaco-editor/editor/editor.api" ||
      spec === "monaco-editor/languages/features/json/tokenization" ||
      spec === "./editorGutter.css"
    )
      imports.push(node.getText(host));
  }
  if (!registrations.some((item) => item.id === "cpp"))
    throw new Error("Missing desktop C++ language registration");
  registrations.push({ id: "json", extensions: [".json", ".jsonc"], aliases: ["JSON", "json"] });
  return [
    "import " + JSON.stringify(codicons) + ";",
    ...imports,
    'import { StandaloneServices } from "monaco-editor/editor/standalone/browser/standaloneServices";',
    'import { DefaultLinesDiffComputer } from "monaco-editor/editor/common/diff/defaultLinesDiffComputer/defaultLinesDiffComputer";',
    'import { guessIndentation } from "monaco-editor/editor/common/model/indentationGuesser";',
    'import { Event } from "monaco-editor/base/common/event";',
    // No disk or worker is needed for a maximum of twelve changed lines.
    "const computer=new DefaultLinesDiffComputer();",
    "StandaloneServices.initialize({diffProviderFactoryService:{createDiffProvider(){return {",
    "  onDidChange:Event.None, dispose(){},",
    "  async computeDiff(a,b,opts){",
    "    const result=computer.computeDiff(a.getLinesContent(),b.getLinesContent(),opts);",
    "    return {changes:result.changes,moves:result.moves,quitEarly:result.hitTimeout,identical:a.getValue()===b.getValue()};",
    "  }",
    "};}}});",
    "const api=monaco;",
    "export function indentation(rows) {",
    "  return guessIndentation({getLineCount:()=>rows.length, getLineContent:n=>rows[n-1],",
    "    getLineLength:n=>rows[n-1].length, getLineCharCode:(n,c)=>rows[n-1].charCodeAt(c)},4,true);",
    "}",
    "for (const language of " +
      JSON.stringify(registrations) +
      ") monaco.languages.register(language);",
    "const definitions=" + declaration(ts, host, "EAGER_MONARCH_LANGUAGES") + ";",
    "for (const [id,def] of definitions){",
    "  monaco.languages.setMonarchTokensProvider(id,def.language);",
    "  monaco.languages.setLanguageConfiguration(id,def.conf);",
    "}",
    'monaco.languages.setTokensProvider("json",createJsonTokenization(true));',
    'let appliedTheme="",probe;',
    namedFunction(ts, host, "tokenHex").getText(host),
    namedFunction(ts, host, "applyTheme").getText(host),
    namedFunction(ts, host, "forceTokenizeVisible").getText(host),
    namedFunction(ts, models, "languageFor").getText(models),
    namedFunction(ts, models, "languageName").getText(models),
    "export const EDITOR_OPTIONS=" + declaration(ts, host, "EDITOR_OPTIONS") + ";",
    "export {monaco};",
  ].join("\n");
}

export function editorPlugin(frontend) {
  const root = path.resolve(frontend);
  const ts = createRequire(path.join(root, "package.json"))("typescript");
  const folder = path.join(root, "src/components/agentic/editor");
  return {
    name: "canopy-desktop-editor",
    setup(builder) {
      // Route even dormant language services to Monaco's supported local
      // fallback. No worker bootstrap, URL-based import or WASM loader ships.
      builder.onLoad(
        {
          filter:
            /[\\/]monaco-editor[\\/]esm[\\/]vs[\\/]editor[\\/]standalone[\\/]browser[\\/]services[\\/]standaloneWebWorkerService\.js$/,
        },
        () => ({
          contents:
            'export class StandaloneWebWorkerService { createWorkerClient() { throw new Error("Only in-process editor services are available"); } }',
        }),
      );
      builder.onLoad(
        {
          filter:
            /[\\/]monaco-editor[\\/]esm[\\/]vs[\\/]editor[\\/]common[\\/]diff[\\/]externalLinesDiffComputer\.js$/,
        },
        (args) => ({
          contents:
            'import { DefaultLinesDiffComputer } from "./defaultLinesDiffComputer/defaultLinesDiffComputer.js"; export async function getExternalLinesDiffComputer(){return new DefaultLinesDiffComputer()}',
          resolveDir: path.dirname(args.path),
        }),
      );
      builder.onResolve({ filter: /^canopy:editor-(?:frame|runtime)$/ }, ({ path }) => ({
        path,
        namespace: "desk-editor",
      }));
      builder.onLoad({ filter: /.*/, namespace: "desk-editor" }, ({ path }) => ({
        contents: path.endsWith("-frame") ? frameSource(ts, folder) : runtimeSource(ts, folder, root),
        resolveDir: folder,
        loader: path.endsWith("-frame") ? "tsx" : "ts",
      }));
    },
  };
}
