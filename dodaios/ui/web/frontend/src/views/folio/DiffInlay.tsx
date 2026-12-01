/**
 * The changes of a run on a local branch, read inside Folio: the list of
 * changed files, and one file's unified diff with both line numbers, added
 * lines green and removed lines red, set in the app's mono on lighter paper.
 *
 * The IDE's own diff view (`sidePanel/explorer/DiffView`) reads hunks the
 * explorer API has already numbered; Folio gets one raw patch, so it parses
 * that itself (`parsePatch`) and paints in the page's colours. A long line
 * wraps beside its gutter, so a narrow window never scrolls sideways.
 */
import { useMemo, useState } from "react";
import { fill, useT } from "@/i18n";
import { useFolioDiff } from "@/hooks/useFolio";
import type { FolioDiffFile } from "@/lib/folioApi";
import { parsePatch, type PatchFile } from "./parsePatch";
import { word } from "./words";

/** Lines of one file painted at once; the rest waits behind a button. */
const LINES_AT_ONCE = 400;

function FileDiff({ file }: { file: PatchFile }) {
  const t = useT();
  const [all, setAll] = useState(false);
  const total = file.hunks.reduce((sum, hunk) => sum + hunk.lines.length, 0);
  let left = all ? Number.POSITIVE_INFINITY : LINES_AT_ONCE;

  if (file.binary) return <p className="folio-quiet folio-diff__note">{t("folio.diff.binary")}</p>;
  if (total === 0) return <p className="folio-quiet folio-diff__note">{t("folio.diff.no_lines")}</p>;

  return (
    <div className="folio-diff__code" data-testid="folio-diff-code">
      {file.hunks.map((hunk, index) => {
        if (left <= 0) return null;
        const lines = hunk.lines.slice(0, left);
        left -= lines.length;
        return (
          <div key={`${hunk.header}-${index}`}>
            <p className="folio-diff__hunk">{hunk.header}</p>
            {lines.map((line, row) => (
              <div key={row} className="folio-diff__line" data-kind={line.kind}>
                <span className="folio-diff__no">{line.oldNo ?? ""}</span>
                <span className="folio-diff__no">{line.newNo ?? ""}</span>
                <span className="folio-diff__mark" aria-hidden="true">
                  {line.kind === "add" ? "+" : line.kind === "del" ? "−" : ""}
                </span>
                <span className="folio-diff__text">{line.text || " "}</span>
              </div>
            ))}
          </div>
        );
      })}
      {!all && total > LINES_AT_ONCE && (
        <button type="button" onClick={() => setAll(true)} className="folio-link folio-diff__more">
          {fill(t("folio.diff.more"), { n: total - LINES_AT_ONCE })}
        </button>
      )}
    </div>
  );
}

export function DiffInlay({ run }: { run: string }) {
  const t = useT();
  const diff = useFolioDiff(run, true);
  const parsed = useMemo(() => parsePatch(diff.data?.patch ?? ""), [diff.data?.patch]);
  const [picked, setPicked] = useState<string | null>(null);

  if (diff.isPending) {
    return (
      <p role="status" className="folio-quiet" data-testid="folio-diff-loading">
        {t("folio.diff.loading")}
      </p>
    );
  }
  if (diff.error || !diff.data) {
    return (
      <p role="alert" className="folio-error" data-testid="folio-diff-error">
        {fill(t("folio.diff.error"), { detail: diff.error?.message ?? "" })}{" "}
        <button type="button" onClick={() => void diff.refetch()} className="folio-link">
          {t("folio.error.retry")}
        </button>
      </p>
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
      <p className="folio-quiet" data-testid="folio-diff-empty">
        {t("folio.diff.empty")}
      </p>
    );
  }
  const current = files.find((file) => file.path === picked) ?? files[0];
  const body = parsed.find((file) => file.path === current.path);

  return (
    <div className="folio-diff" data-testid="folio-diff">
      <ul className="folio-diff__files" aria-label={t("folio.diff.files")}>
        {files.map((file) => (
          <li key={file.path}>
            <button
              type="button"
              aria-pressed={file.path === current.path}
              data-testid="folio-diff-file"
              onClick={() => setPicked(file.path)}
              className="folio-diff__file"
            >
              <span className="folio-diff__path folio-mono">{file.path}</span>
              {file.status && <span className="folio-diff__status">{word(t, "diff.status", file.status)}</span>}
              <span className="folio-diff__stat" data-kind="add">
                +{file.additions}
              </span>
              <span className="folio-diff__stat" data-kind="del">
                −{file.deletions}
              </span>
            </button>
          </li>
        ))}
      </ul>
      {body ? <FileDiff key={current.path} file={body} /> : <p className="folio-quiet folio-diff__note">{t("folio.diff.no_lines")}</p>}
      {diff.data.truncated && (
        <p className="folio-quiet folio-diff__note" data-testid="folio-diff-truncated">
          {t("folio.diff.truncated")}
        </p>
      )}
    </div>
  );
}
