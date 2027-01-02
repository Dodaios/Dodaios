import { Fragment, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { useThemeValue } from "@/hooks/useTheme";
import { previewLanguage } from "@/components/agentic/editor/fileLanguage";
import { prepareGrammar, preparedGrammar } from "@/components/agentic/editor/syntaxAssets";
import { previewTokens } from "@/components/agentic/editor/textMate";
import type { DiffHunk } from "@/components/agentic/sidePanel/explorer/explorerApi";
import { extractEditorDiff } from "./editHunks";

/** Rows drawn before the editor takes over; a huge file shows a window around the target. */
const MAX_ROWS = 1500;
/** Rows kept above the target line inside that window. */
const ROWS_ABOVE = 300;

/**
 * The file as the editor will show it — line numbers, added lines in green,
 * removed lines in red — drawn with plain elements while the editor itself
 * still loads. The first file opened after a start shows at once with its
 * changes instead of waiting for the editor's code; the editor replaces it
 * in place.
 *
 * Line numbers come from CSS, and removed lines cannot be selected, so a
 * selection copies the file's own text.
 */
export function QuickFileView({ path, text, hunks, line, label }: {
  path?: string;
  text: string;
  hunks: readonly DiffHunk[] | null;
  /** The line the answer pointed at; else the first change is brought into view. */
  line?: number;
  /** Accessible name while the editor loads. */
  label: string;
}) {
  const overlay = useMemo(() => (hunks?.length ? extractEditorDiff(hunks) : null), [hunks]);
  const language = path ? previewLanguage(path) : "plaintext";
  const plain = language === "plaintext";
  const dark = useThemeValue() === "dark";
  const [, refresh] = useState(0);
  const grammar = language && preparedGrammar(language);
  useLayoutEffect(() => {
    if (!language || plain || grammar) return;
    let current = true;
    void prepareGrammar(language).then(() => { if (current) refresh((value) => value + 1); });
    return () => { current = false; };
  }, [language, grammar, plain]);

  // Only tokenize a bounded prefix. A deep jump needs the model's real line state.
  const lines = useMemo(() => text.split(/\r?\n/, plain ? undefined : 100), [text, plain]);
  const tokens = useMemo(() => grammar ? previewTokens(grammar, lines, dark) : null, [grammar, lines, dark]);
  const target = Math.max(1, Math.min(lines.length, line ?? overlay?.firstChangedLine ?? 1));
  const start = Math.max(0, Math.min(target - 1 - ROWS_ABOVE, lines.length - MAX_ROWS));
  const end = Math.min(lines.length, start + MAX_ROWS);
  const added = useMemo(() => new Set(overlay?.addedLines ?? []), [overlay]);
  const removedAfter = useMemo(() => {
    const map = new Map<number, string[]>();
    for (const block of overlay?.deletedBlocks ?? []) {
      map.set(block.afterLineNumber, [...(map.get(block.afterLineNumber) ?? []), ...block.lines]);
    }
    return map;
  }, [overlay]);
  const scroller = useRef<HTMLDivElement | null>(null);
  const targetRow = useRef<HTMLSpanElement | null>(null);

  useLayoutEffect(() => {
    const box = scroller.current;
    const row = targetRow.current;
    if (!box || !row || target <= 1) return;
    // Like the editor: the target a third down the view, when it is not in view already.
    const top = row.offsetTop - box.offsetTop;
    if (top < box.scrollTop || top > box.scrollTop + box.clientHeight - 20) {
      box.scrollTop = Math.max(0, top - box.clientHeight / 3);
    }
  }, [target, start, tokens]);

  const removedRows = (after: number) => removedAfter.get(after)?.map((removed, index) => (
    <span key={`r${after}:${index}`} aria-hidden data-removed=""
      className="block select-none whitespace-pre bg-destructive/15 pl-[calc(4ch+2rem)] text-destructive line-through decoration-destructive/40">
      {removed || " "}
    </span>
  ));

  if (!plain && (!tokens || (line ?? overlay?.firstChangedLine ?? 1) > lines.length)) {
    return <div role="status" aria-busy="true" className="p-3 text-sm text-muted-foreground">{label}</div>;
  }

  const rows: ReactNode[] = [];
  if (start === 0) rows.push(<Fragment key="r0">{removedRows(0)}</Fragment>);
  for (let index = start; index < end; index += 1) {
    const number = index + 1;
    rows.push(<Fragment key={number}>
      {index > start && "\n"}
      <span ref={number === target ? targetRow : undefined} data-n={number}
        className={`block whitespace-pre before:mr-4 before:inline-block before:w-[4ch] before:select-none before:text-right before:text-muted-foreground/70 before:content-[attr(data-n)] ${added.has(number) ? "bg-success/15" : ""}`}>
        {tokens ? tokens[index].map((token) =>
          <span key={token.start} style={{ color: token.color }}>{token.text}</span>) : lines[index]}
      </span>
      {removedRows(number)}
    </Fragment>);
  }

  return <div ref={scroller} data-testid="side-file-preview" aria-busy="true" aria-label={label}
    className="h-full overflow-auto py-2 pl-2 pr-3 font-mono text-[13px] leading-5 text-foreground">
    {rows}
  </div>;
}
