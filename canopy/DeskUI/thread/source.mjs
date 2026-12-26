/**
 * Compile the desktop's own presentational declarations into the 3D desk.
 * Keep its controllers (accounts, requests, navigation, mutation and memory)
 * out of the graph. The source checkout is an input to the build only.
 */
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";

function localRunners(root) {
  // Resolve only the static agent registry rows. A custom installation,
  // account, API provider or machine name never belongs in the bundle.
  const source = readFileSync(path.resolve(root, "../../../agent_chat/catalog.py"), "utf8").replaceAll(
    "\r\n",
    "\n",
  );
  const entries = [];
  for (const [row] of source.matchAll(/^    ProviderRow\(\n[\s\S]*?^    \),/gm)) {
    const field = (name) =>
      row.match(new RegExp("^        " + name + '="([^"\\\\\\r\\n]+)",', "m"))?.[1];
    const agent = field("agent"),
      runner = field("runner"),
      label = field("label");
    if (agent && label && runner && /^[a-z0-9-]+-cli$/.test(runner)) {
      if (entries.some(([key]) => key === runner)) throw Error("Ambiguous agent registry");
      entries.push([runner, { agent, label }]);
    }
  }
  if (!entries.length) throw Error("Missing registered desktop agents");
  return entries;
}

function readParts(root) {
  const ts = createRequire(path.join(root, "package.json"))("typescript");
  const src = path.resolve(root, "src/components");
  const directory = "agentic/threads/";
  const read = (filename) =>
    ts.createSourceFile(
      filename,
      readFileSync(path.join(src, filename), "utf8"),
      ts.ScriptTarget.Latest,
      true,
      ts.ScriptKind.TSX,
    );
  const title = read(directory + "ThreadHeader.tsx");
  const timeline = read(directory + "ThreadTimeline.tsx");
  const composer = read(directory + "ThreadComposer.tsx");
  const pickers = read(directory + "ThreadPickers.tsx");
  const brain = read("agentchat/ComposerBrainPicker.tsx");
  const branch = read(directory + "ThreadBranchBar.tsx");
  const overview = read(directory + "ThreadOverview.tsx");
  const printer = ts.createPrinter({ removeComments: true });

  function declarations(file, names) {
    return names
      .map((name) => {
        const match = file.statements.find((s) =>
          ts.isFunctionDeclaration(s)
            ? s.name?.text === name
            : ts.isVariableStatement(s) &&
              s.declarationList.declarations.length === 1 &&
              s.declarationList.declarations[0].name.getText(file) === name,
        );
        if (!match) throw Error(file.fileName + " dropped " + name);
        return printer.printNode(ts.EmitHint.Unspecified, match, file);
      })
      .join("\n");
  }

  // Pull the header, overview and compose card from the desktop JSX. Exclude
  // event handlers, payload-dependent trays and private storage entirely.
  // The disabled rich pickers become inert versions of their closed triggers.
  function project(file, anchor, header) {
    const matches = [];
    function find(node) {
      if (
        ts.isJsxElement(node) &&
        node.openingElement.attributes.properties.some(
          (p) =>
            ts.isJsxAttribute(p) &&
            p.name.text === anchor[0] &&
            (anchor.length === 1 || p.initializer?.text === anchor[1]),
        )
      )
        matches.push(node);
      ts.forEachChild(node, find);
    }
    find(file);
    if (matches.length !== 1) throw Error("No unique desktop surface " + anchor.join("/"));
    const omit = new Set([
      "DoneGateLabel",
      "GitHubStatusBadge",
      "ApprovalPanel",
      "QuestionPanel",
      "ThreadCommits",
      "ThreadLoop",
      // These controls require a handoff provider or a paused debugger.
      // Neither capability exists on an observer-only workstation.
      "ThreadCloudShortcut",
      "ComposerDebugStrip",
      "ComposerDebugAttach",
    ]);
    const trigger = new Set(["AgentModelPicker", "EffortPicker", "AccessPicker", "DictationButton"]);
    const transform = ts.transform(matches[0], [
      (context) => {
        const f = context.factory;
        function visit(node) {
          // A public roster badge is not a copyable application thread code.
          // Retain the host's type treatment and remove its copy affordance.
          if (
            header &&
            ts.isJsxElement(node) &&
            node.openingElement.attributes.properties.some(
              (attr) => ts.isJsxAttribute(attr) && attr.initializer?.text === "thread-header-code",
            )
          ) {
            const attrs = node.openingElement.attributes.properties.filter(
              (attr) => ts.isJsxAttribute(attr) && attr.name.getText(file) === "className",
            );
            const span = f.createIdentifier("span");
            return f.createJsxElement(
              f.createJsxOpeningElement(
                span,
                undefined,
                f.createJsxAttributes([
                  ...attrs,
                  f.createJsxAttribute(
                    f.createIdentifier("data-testid"),
                    f.createStringLiteral("thread-roster-badge"),
                  ),
                ]),
              ),
              node.children,
              f.createJsxClosingElement(span),
            );
          }
          if (ts.isJsxAttribute(node) && /^(?:ref$|on[A-Z])/.test(node.name.getText(file)))
            return undefined;
          if (ts.isJsxSelfClosingElement(node)) {
            const tag = node.tagName.getText(file);
            if (omit.has(tag)) return undefined;
            if (file === overview && tag === "ThreadOverviewBranch")
              return f.createJsxExpression(undefined, f.createIdentifier("children"));
            if (trigger.has(tag))
              return f.updateJsxSelfClosingElement(
                node,
                node.tagName,
                undefined,
                f.createJsxAttributes([]),
              );
            if (tag === "textarea") {
              const attrs = node.attributes.properties.filter(
                (attr) =>
                  ts.isJsxAttribute(attr) &&
                  ["className", "rows", "aria-label", "data-testid"].includes(attr.name.getText(file)),
              );
              return f.updateJsxSelfClosingElement(
                node,
                node.tagName,
                undefined,
                f.createJsxAttributes([
                  ...attrs,
                  f.createJsxAttribute(f.createIdentifier("readOnly")),
                  f.createJsxAttribute(
                    f.createIdentifier("placeholder"),
                    f.createJsxExpression(undefined, f.createIdentifier("placeholder")),
                  ),
                ]),
              );
            }
          }
          if (ts.isJsxExpression(node) && ts.isJsxElement(node.parent) && node.expression) {
            const expr = node.expression;
            // A passive display has no dictation or handover session. Project
            // only the desktop's normal input row, never the waveform branch.
            if (
              file === composer &&
              ts.isConditionalExpression(expr) &&
              expr.condition.getText(file).replace(/\s+/g, " ") ===
                "dictation.dictating || dictation.finishing"
            )
              return f.createJsxExpression(undefined, ts.visitNode(expr.whenFalse, visit));
            if (file === composer && ts.isIdentifier(expr) && expr.text === "handover")
              return undefined;
            if (
              header &&
              ts.isConditionalExpression(expr) &&
              expr.condition.getText(file) === "renaming === null"
            )
              return ts.visitNode(expr.whenTrue, visit);
            // Keep the project chip. Disk, network and branch providers have
            // no read permissions and therefore cannot contribute their rows.
            if (file === overview && expr.getText(file).startsWith("place &&")) return node;
            // No attachment, draft text, request or microphone state exists here.
            if (
              !header &&
              ts.isBinaryExpression(expr) &&
              expr.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken
            )
              return undefined;
          }
          return ts.visitEachChild(node, visit, context);
        }
        return (node) => ts.visitNode(node, visit);
      },
    ]);
    try {
      const code = printer.printNode(ts.EmitHint.Unspecified, transform.transformed[0], file);
      if (
        /\bon[A-Z]\w*=|\bref=|\b(?:useEffect|fetch|requestAnimationFrame|window|document|localStorage)\b/.test(
          code,
        )
      )
        throw Error("The projected desktop markup needs a safety review.");
      return code;
    } finally {
      transform.dispose();
    }
  }
  const header = project(title, ["data-testid", "thread-header"], true);
  const card = project(composer, ["data-thread-mention-drop"], false);
  const panel = project(overview, ["data-testid", "thread-overview"], false);
  return [
    'import { useState } from "react";',
    'import { ChevronRight, FileDiff, FileDown, FolderGit2, FolderTree, LayoutList, Loader2, Maximize2, Minimize2, MoreHorizontal, Plus, Square, SquareTerminal, ArrowUp, X } from "lucide-react";',
    'import { AgentMark } from "@/components/agentic/AgentMark";',
    'import { cn } from "@/lib/utils";',
    'import { useT, fill } from "@/i18n";',
    declarations(title, ["ACTION", "Action"]),
    declarations(timeline, ["WorkRow", "STEP_ROW", "StepRow", "Target"]),
    declarations(pickers, ["TRIGGER", "Separator", "agentName"]),
    declarations(brain, ["COMPOSER_CONTROL_CLASS"]),
    declarations(branch, ["BUTTON"]),
    declarations(overview, ["ROW", "Heading", "TabRow"]),
    "export { WorkRow, StepRow, Target, TRIGGER, BUTTON, Separator, Heading, TabRow, ROW };",
    "const providers = new Map(" + JSON.stringify(localRunners(root)) + ");",
    "export function providerFor(runner) { const p = providers.get(runner); return p ? {agent:p.agent, label:agentName(p)} : null; }",
    // The projected stamp already uses the local clock. The untrusted
    // session identifier is never forwarded as an actionable thread code.
    "const clock = value => value;",
    'function ThreadTitleText({session, className, testId}) { return <span data-testid={testId} className={cn("truncate",className)}>{session.title}</span> }',
    "export function DeskHeader({title,mark,code,folder,busy,navCollapsed}) {",
    "const t=useT(), listed=null, session={title}, menuOpen=false, exporting=false, overview={shown:false};",
    "return (" + header + ");}",
    "export function DeskOverview({folder,children}) {",
    'const t=useT(), floating=true, maxHeight=661, place=folder, inPanel=key=>t("ide_side_panel.tabs."+key);',
    "return (" + panel + ");}",
    "export function DeskCard({working,placeholder,AgentModelPicker,EffortPicker,AccessPicker,DictationButton}) {",
    "const t=useT(), files={dragging:false},carrying=false, mentionDrag=false, ink=false,canSend=false,starting=false,busy=false;",
    "return (" + card + ");}",
  ].join("\n");
}

export function threadParts(frontend) {
  const root = path.resolve(frontend);
  return {
    name: "canopy-thread-parts",
    setup(builder) {
      builder.onResolve({ filter: /^canopy:thread-parts$/ }, () => ({
        path: "thread-parts.tsx",
        namespace: "canopy-readonly",
      }));
      builder.onLoad({ filter: /.*/, namespace: "canopy-readonly" }, () => ({
        contents: readParts(root),
        resolveDir: root,
        loader: "tsx",
      }));
    },
  };
}
