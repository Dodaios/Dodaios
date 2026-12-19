import { useLayoutEffect, useRef } from "react";
import { Frame } from "canopy:editor-frame";
import {
  EDITOR_OPTIONS,
  applyTheme,
  forceTokenizeVisible,
  indentation,
  languageFor,
  languageName,
  monaco,
} from "canopy:editor-runtime";
import type { DeskData, DeskEdit } from "../contract";
import { project, type WindowFrame } from "./projection";
import "./editor.css";

function gutter(numbers: number[]) {
  return {
    lineNumbers: numbers.some(Boolean)
      ? (row: number) => String(numbers[row - 1] || "")
      : ("off" as const),
    lineNumbersMinChars: Math.max(5, String(Math.max(0, ...numbers)).length),
  };
}

function createSurface(node: HTMLDivElement, frame: WindowFrame, language: string) {
  applyTheme(document.documentElement.classList.contains("dark"));
  const text = monaco.editor.createModel(frame.source, language);
  const before = frame.before !== undefined ? monaco.editor.createModel(frame.before, language) : null;
  const options = {
    ...EDITOR_OPTIONS,
    // Monaco measures a nested diff container before its first font/layout
    // pass. Start both panes at the size of the mounted desktop surface.
    dimension: { width: node.clientWidth, height: node.clientHeight },
    theme: "jarvis",
    readOnly: true,
    domReadOnly: true,
    contextmenu: false,
    links: false,
    dragAndDrop: false,
    dropIntoEditor: { enabled: false },
    pasteAs: { enabled: false },
    hover: { enabled: "off" as const },
    wordBasedSuggestions: "off" as const,
    quickSuggestions: false,
    tabIndex: -1,
    ...gutter(frame.numbers),
    renderLineHighlightOnlyWhenFocus: false,
    cursorBlinking: "solid" as const,
  };
  forceTokenizeVisible(text, frame.line);
  const diff = before
    ? monaco.editor.createDiffEditor(node, {
        ...options,
        minimap: { enabled: false },
        stickyScroll: { enabled: false },
        scrollbar: { ...EDITOR_OPTIONS.scrollbar, vertical: "hidden", verticalScrollbarSize: 0 },
        originalEditable: false,
        renderSideBySide: true,
        useInlineViewWhenSpaceIsLimited: true,
        renderSideBySideInlineBreakpoint: 900,
      })
    : null;
  // Own the debounced comparison as well as both text models. A receipt
  // can be revoked while Monaco still has a recomputation scheduled.
  const comparison = before && diff ? diff.createViewModel({ original: before, modified: text }) : null;
  if (before && diff && comparison) {
    forceTokenizeVisible(before);
    diff.setModel(comparison);
    diff.getOriginalEditor().updateOptions(gutter(frame.beforeNumbers));
  }
  const editor = diff?.getModifiedEditor() ?? monaco.editor.create(node, { ...options, model: text });
  const marks = editor.createDecorationsCollection();
  let active = true;
  // CEF can have its first frame ready before the local mono face is decoded.
  const metrics = () => {
    if (!active) return;
    monaco.editor.remeasureFonts();
    (diff ?? editor).layout({ width: node.clientWidth, height: node.clientHeight });
    diff?.getOriginalEditor().render(true);
    editor.render(true);
  };
  if (document.fonts) void document.fonts.ready.then(metrics);
  return {
    paint(next: WindowFrame, edit: DeskEdit) {
      if (text.getValue() !== next.source) text.setValue(next.source);
      if (before && before.getValue() !== next.before) before.setValue(next.before ?? "");
      forceTokenizeVisible(text, next.line);
      const position = { lineNumber: next.line, column: next.column };
      editor.setPosition(position);
      const hints = [];
      if (next.caret && !diff) {
        const color = edit.operation === "create" ? "added" : "modified";
        hints.push({
          range: new monaco.Range(next.begin + 1, 1, next.line, 1),
          options: { isWholeLine: true, linesDecorationsClassName: "jarvis-gutter-" + color },
        });
      }
      if (next.caret)
        hints.push({
          range: new monaco.Range(next.line, next.column, next.line, next.column),
          options: { afterContentClassName: "canopy-observed-caret", showIfCollapsed: true },
        });
      marks.set(hints);
      editor.revealPositionInCenterIfOutsideViewport(position, monaco.editor.ScrollType.Immediate);
      diff?.getOriginalEditor().render(true);
      editor.render(true);
    },
    dispose() {
      active = false;
      marks.clear();
      if (diff) {
        diff.setModel(null);
        comparison?.dispose();
        diff.dispose();
      } else {
        editor.setModel(null);
        editor.dispose();
      }
      before?.dispose();
      text.dispose();
    },
  };
}

function Surface({ edit, frame, language }: { edit: DeskEdit; frame: WindowFrame; language: string }) {
  const host = useRef<HTMLDivElement>(null);
  const surface = useRef<ReturnType<typeof createSurface> | null>(null);
  // Each native step arrives as fresh JSON. Reuse models across all steps
  // of the same view, even though its arrays have new identities.
  const rows = frame.numbers.join(",");
  const priorRows = frame.beforeNumbers.join(",");
  useLayoutEffect(() => {
    if (!host.current) return;
    const lens = createSurface(host.current, frame, language);
    surface.current = lens;
    return () => {
      surface.current = null;
      lens.dispose();
    };
  }, [edit.name, edit.diff, edit.revision, rows, priorRows, language]);
  useLayoutEffect(() => {
    surface.current?.paint(frame, edit);
  });
  return (
    <div className="absolute inset-0 overflow-hidden" ref={host} data-testid="code-editor-surface" />
  );
}

/** Only an authorized receipt can supply these ephemeral text models. */
export function Editor({ data }: { data: DeskData }) {
  const edit = data.edit;
  if (!edit?.lines?.length) return null;
  const frame = project(edit);
  const language = languageFor(edit.name);
  const saved = edit.snapshot && !edit.diff && edit.offset === 1 && edit.truncated === false;
  const notice = [frame.rolling && data.words.replay, !saved && data.words.limited]
    .filter(Boolean)
    .join(" · ");
  const cursor = {
    language: languageName(language),
    line: frame.caret ? frame.numbers[frame.line - 1] : 0,
    column: frame.column,
    selected: 0,
    ...(saved ? indentation(edit.lines) : {}),
  };
  return (
    <Frame
      edit={edit}
      cursor={cursor}
      changes={data.words.changes}
      notice={notice}
      saved={saved && !frame.rolling}
    >
      <Surface edit={edit} frame={frame} language={language} />
    </Frame>
  );
}
