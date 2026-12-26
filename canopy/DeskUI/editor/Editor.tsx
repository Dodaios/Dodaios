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
import { Code2 } from "lucide-react";
import type { DeskData, LiveEdit } from "../contract";
import { useT } from "../i18n";
import { elapsed, liveUntil, pageAt, pageId, pageOf, usePlayback, type Page } from "../playback";
import { spots } from "../spots";
import "./editor.css";

function gutter(numbers: number[]) {
  return {
    lineNumbers: numbers.some(Boolean)
      ? (row: number) => String(numbers[row - 1] || "")
      : ("off" as const),
    lineNumbersMinChars: Math.max(5, String(Math.max(0, ...numbers)).length),
  };
}

function createSurface(node: HTMLDivElement, page: Page, language: string) {
  applyTheme(document.documentElement.classList.contains("dark"));
  const text = monaco.editor.createModel(page.source, language);
  // Offsets count one unit per line break, whatever the platform prefers.
  text.setEOL(monaco.editor.EndOfLineSequence.LF);
  const editor = monaco.editor.create(node, {
    ...EDITOR_OPTIONS,
    // Zoomed like an editor that a visitor reads from behind the chair.
    fontSize: 19,
    lineHeight: 27,
    minimap: { enabled: false },
    // Monaco measures before its first font and layout pass. Start at the
    // size of the mounted desktop surface.
    dimension: { width: node.clientWidth, height: node.clientHeight },
    theme: "jarvis",
    model: text,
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
    ...gutter(page.numbers),
    renderLineHighlightOnlyWhenFocus: false,
    cursorBlinking: "solid" as const,
  });
  const marks = editor.createDecorationsCollection();
  let numbers = page.numbers.join(",");
  let active = true;
  // CEF can have its first frame ready before the local mono face is decoded.
  const metrics = () => {
    if (!active) return;
    monaco.editor.remeasureFonts();
    editor.layout({ width: node.clientWidth, height: node.clientHeight });
    editor.render(true);
  };
  if (document.fonts) void document.fonts.ready.then(metrics);
  return {
    /** Where a character is on the page, for the operator's arrow. */
    locate(offset: number) {
      const place = editor.getScrolledVisiblePosition(text.getPositionAt(offset));
      const box = node.getBoundingClientRect();
      const scale = node.clientWidth ? box.width / node.clientWidth : 1;
      return place && { x: box.left + place.left * scale, y: box.top + (place.top + 13) * scale };
    },
    paint(next: Page, created: boolean) {
      if (text.getValue() !== next.source) text.setValue(next.source);
      const rows = next.numbers.join(",");
      if (rows !== numbers) {
        numbers = rows;
        editor.updateOptions(gutter(next.numbers));
      }
      const caret = text.getPositionAt(next.caret);
      forceTokenizeVisible(text, caret.lineNumber);
      editor.setPosition(caret);
      const point = monaco.Range.fromPositions(caret);
      const hints: { range: InstanceType<typeof monaco.Range>; options: object }[] = next.touched.map(
        ([from, to]) => ({
          range: new monaco.Range(from, 1, to, 1),
          options: {
            isWholeLine: true,
            linesDecorationsClassName: "jarvis-gutter-" + (created ? "added" : "modified"),
          },
        }),
      );
      if (next.selection)
        hints.push({
          range: monaco.Range.fromPositions(
            text.getPositionAt(next.selection[0]),
            text.getPositionAt(next.selection[1]),
          ),
          options: { inlineClassName: "canopy-selection" },
        });
      hints.push({
        range: point,
        options: { beforeContentClassName: "canopy-observed-caret", showIfCollapsed: true },
      });
      if (next.ghost)
        hints.push({
          range: point,
          options: {
            showIfCollapsed: true,
            after: { content: next.ghost, inlineClassName: "canopy-ghost" },
          },
        });
      marks.set(hints);
      editor.revealPositionInCenterIfOutsideViewport(caret, monaco.editor.ScrollType.Immediate);
      editor.render(true);
    },
    dispose() {
      active = false;
      marks.clear();
      editor.setModel(null);
      editor.dispose();
      text.dispose();
    },
  };
}

function Surface({
  id,
  page,
  created,
  language,
}: {
  id: string;
  page: Page;
  created: boolean;
  language: string;
}) {
  const host = useRef<HTMLDivElement>(null);
  const surface = useRef<ReturnType<typeof createSurface> | null>(null);
  // One model per document. Each key changes its text, never the widget.
  useLayoutEffect(() => {
    if (!host.current) return;
    const lens = createSurface(host.current, page, language);
    surface.current = lens;
    spots.locate = lens.locate;
    return () => {
      surface.current = null;
      if (spots.locate === lens.locate) spots.locate = null;
      lens.dispose();
    };
  }, [id, language]);
  useLayoutEffect(() => {
    surface.current?.paint(page, created);
  });
  return (
    <div className="absolute inset-0 overflow-hidden" ref={host} data-testid="code-editor-surface" />
  );
}

/** A watched desk always has its editor open, before the first code as well. */
export function Editor({ data }: { data: DeskData }) {
  const live = data.live!;
  const id = usePlayback(
    () => pageOf(live)?.id ?? "",
    (value) => value,
    liveUntil(live),
  );
  const edit = pageOf(live);
  if (!edit) return <EmptyEditor />;
  return <Document key={id} edit={edit} data={data} />;
}

function EmptyEditor() {
  const t = useT();
  return (
    <div
      data-testid="code-editor-empty"
      className="flex h-full flex-col items-center justify-center gap-4 bg-background text-muted-foreground"
    >
      <Code2 className="h-14 w-14 opacity-40" strokeWidth={1.4} />
      <span className="text-xl">{t("code_editor.open_file")}</span>
    </div>
  );
}

function Document({ edit, data }: { edit: LiveEdit; data: DeskData }) {
  const live = data.live!;
  const page = usePlayback(
    () => pageAt(edit, live.moves, elapsed(edit.start)),
    pageId,
    liveUntil(live),
  );
  const language = languageFor(edit.name);
  const whole = !edit.partial;
  const notice = [
    page.playing && data.words.replay,
    edit.state === "error" && data.words.error,
    !whole && data.words.limited,
  ]
    .filter(Boolean)
    .join(" · ");
  const before = page.source.slice(0, page.caret);
  const row = before.split("\n").length;
  const cursor = {
    language: languageName(language),
    line: page.numbers[row - 1] || 0,
    column: before.length - before.lastIndexOf("\n"),
    selected: 0,
    ...(whole ? indentation(page.source.split("\n")) : {}),
  };
  const file = { name: edit.name, paths: live.paths ?? [] };
  return (
    <Frame
      file={file}
      cursor={cursor}
      notice={notice}
      saved={whole && !page.playing}
      dirty={page.dirty}
    >
      <Surface id={edit.id} page={page} created={edit.operation === "create"} language={language} />
    </Frame>
  );
}
