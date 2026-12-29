/**
 * The changes of a run on a local branch, read inside Folio: the list of
 * changed files, and one file's unified diff with both line numbers, added
 * lines green and removed lines red, set in the app's mono on a lifted ground.
 *
 * The IDE's own diff view (`sidePanel/explorer/DiffView`) reads hunks the
 * explorer API has already numbered; Folio gets one raw patch, so it parses
 * that itself (`parsePatch`) and paints with the app's diff tokens. A long line
 * wraps beside its gutter, so a narrow window never scrolls sideways.
 */
import { useMemo, useState } from "react";
import { fill, useT } from "@/i18n";
import { useFolioDiff } from "@/hooks/useFolio";
import type { FolioDiffFile } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { ErrorLine, TextLink } from "./parts";
import { parsePatch, type PatchFile } from "./parsePatch";
import { word } from "./words";

const NOTE = "px-3 py-2 text-sm text-muted-foreground";
const ADD_INK = "text-[hsl(var(--diff-add))]";
const DEL_INK = "text-[hsl(var(--diff-del))]";
/** Old number, new number, the mark, the text; a long line wraps beside its gutter. */
const LINE = "grid grid-cols-[3rem_3rem_1.25rem_minmax(0,1fr)] leading-5";
const NUMBER = "select-none pr-2 text-right text-xs leading-5 tabular-nums text-foreground-faint";
const LINE_TONE: Record<string, string> = {
  add: "bg-[hsl(var(--diff-add-bg)/0.18)] text-[hsl(var(--diff-add))]",
  del: "bg-[hsl(var(--diff-del-bg)/0.2)] text-[hsl(var(--diff-del))]",
  ctx: "text-foreground-secondary",
};

/** Lines of one file painted at once; the rest waits behind a button. */
const LINES_AT_ONCE = 400;

function FileDiff({ file }: { file: PatchFile }) {
  const t = useT();
  const [all, setAll] = useState(false);
  const total = file.hunks.reduce((sum, hunk) => sum + hunk.lines.length, 0);
  let left = all ? Number.POSITIVE_INFINITY : LINES_AT_ONCE;

  if (file.binary) return <p className={NOTE}>{t("folio.diff.binary")}</p>;
  if (total === 0) return <p className={NOTE}>{t("folio.diff.no_lines")}</p>;

  return (
    <div className="overflow-hidden font-mono text-sm" data-testid="folio-diff-code">
      {file.hunks.map((hunk, index) => {
        if (left <= 0) return null;
        const lines = hunk.lines.slice(0, left);
        left -= lines.length;
        return (
          <div key={`${hunk.header}-${index}`}>
            <p className="bg-secondary px-3 py-1 text-xs text-muted-foreground">{hunk.header}</p>
            {lines.map((line, row) => (
              <div key={row} className={cn(LINE, LINE_TONE[line.kind])} data-kind={line.kind}>
                <span className={NUMBER} data-cell="no">{line.oldNo ?? ""}</span>
                <span className={NUMBER} data-cell="no">{line.newNo ?? ""}</span>
                <span className="select-none text-center" aria-hidden="true">
                  {line.kind === "add" ? "+" : line.kind === "del" ? "−" : ""}
                </span>
                <span className="min-w-0 whitespace-pre-wrap break-words pr-3">{line.text || " "}</span>
              </div>
            ))}
          </div>
        );
      })}
      {!all && total > LINES_AT_ONCE && (
        <TextLink onClick={() => setAll(true)} className="m-3 font-sans">
          {fill(t("folio.diff.more"), { n: total - LINES_AT_ONCE })}
        </TextLink>
      )}
    </div>
  );
}

export function DiffInlay({ run, head }: { run: string; head: string }) {
  const t = useT();
  const diff = useFolioDiff(run, head, true);
  const parsed = useMemo(() => parsePatch(diff.data?.patch ?? ""), [diff.data?.patch]);
  const [picked, setPicked] = useState<string | null>(null);

  if (diff.isPending) {
    return (
      <p role="status" className="text-sm text-muted-foreground" data-testid="folio-diff-loading">
        {t("folio.diff.loading")}
      </p>
    );
  }
  if (diff.error || !diff.data) {
    return (
      <ErrorLine data-testid="folio-diff-error">
        {fill(t("folio.diff.error"), { detail: diff.error?.message ?? "" })}{" "}
        <TextLink onClick={() => void diff.refetch()}>{t("folio.error.retry")}</TextLink>
      </ErrorLine>
    );
  }

  // The file list is the backend's; a file the patch names but the list lacks still gets a row.
  const listed = new Set(diff.data.files.map((file) => file.path));
  const files: FolioDiffFile[] = [
    ...diff.data.files,
    ...parsed
      .filter((file) => file.path && !listed.has(file.path))
      .map((file) => ({ path: file.path, status: "", additions: 0, deletions: 0 })),
  ];
  if (files.length === 0) {
    return (
      <p className="text-sm text-muted-foreground" data-testid="folio-diff-empty">
        {t("folio.diff.empty")}
      </p>
    );
  }
  const current = files.find((file) => file.path === picked) ?? files[0];
  const body = parsed.find((file) => file.path === current.path);

  return (
    <div className="overflow-hidden rounded-md border border-border" data-testid="folio-diff">
      <ul className="flex flex-col border-b border-border p-1" aria-label={t("folio.diff.files")}>
        {files.map((file) => (
          <li key={file.path}>
            <button
              type="button"
              aria-pressed={file.path === current.path}
              data-testid="folio-diff-file"
              onClick={() => setPicked(file.path)}
              className={cn(
                "flex w-full items-center gap-3 rounded px-2 py-1.5 text-left text-sm transition-colors",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                file.path === current.path ? "bg-secondary text-foreground-strong" : "text-foreground-secondary hover:bg-secondary",
              )}
            >
              <span className="min-w-0 flex-1 break-all font-mono">{file.path}</span>
              {file.status && <span className="text-xs text-muted-foreground">{word(t, "diff.status", file.status)}</span>}
              <span className={cn("font-mono text-xs tabular-nums", ADD_INK)}>
                +{file.additions}
              </span>
              <span className={cn("font-mono text-xs tabular-nums", DEL_INK)}>
                −{file.deletions}
              </span>
            </button>
          </li>
        ))}
      </ul>
      {body ? <FileDiff key={current.path} file={body} /> : <p className={NOTE}>{t("folio.diff.no_lines")}</p>}
      {diff.data.truncated && (
        <p className={cn(NOTE, "border-t border-border")} data-testid="folio-diff-truncated">
          {t("folio.diff.truncated")}
        </p>
      )}
    </div>
  );
}
