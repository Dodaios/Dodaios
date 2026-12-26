import { useEffect, useState } from "react";
import { MessageSquare, Trash2, X } from "lucide-react";
import { cn } from "@/lib/utils";
import type { Detail, LineNote } from "@/views/codeReview/api";
import { GHOST_XS, ICON_XS, POPUP, Segmented, usePopover, usePrText } from "./pullRequestParts";
import type { RunDecision } from "./PullRequestActions";
import { useInlineConfirm } from "./useInlineConfirm";

type Verdict = "COMMENT" | "APPROVE" | "REQUEST_CHANGES";

const SUBMIT = "inline-flex h-7 items-center rounded-md bg-accent px-2.5 text-xs font-medium text-accent-foreground hover:bg-accent/90 disabled:opacity-50";
const TEXTAREA = "block w-full resize-y rounded-md border border-border bg-background p-2 text-xs outline-none focus:border-muted-foreground";

function CommentForm({ pr, run, pending, close }: { pr: Detail; run: RunDecision; pending: string | null; close: () => void }) {
  const t = usePrText();
  const [text, setText] = useState("");
  const confirm = useInlineConfirm(`${pr.repo}#${pr.number}:composer`);
  const comment = async () => {
    if (text.trim() && await run({ action: "NOTE", text })) { setText(""); close(); }
  };
  const closeWith = async () => {
    if (text.trim() && !await run({ action: "NOTE", text })) return;
    if (await run({ action: "CLOSE" })) { setText(""); close(); }
  };
  const reopenWith = async () => {
    if (!await run({ action: "REOPEN" })) return;
    if (!text.trim() || await run({ action: "NOTE", text })) { setText(""); close(); }
  };
  return <form onSubmit={(event) => { event.preventDefault(); void comment(); }}>
    <textarea autoFocus rows={5} aria-label={t("comment_on")} placeholder={t("comment_placeholder")} value={text} maxLength={65536}
      data-testid="pr-composer-comment" onChange={(event) => setText(event.target.value)} className={TEXTAREA}
      onKeyDown={(event) => { if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) { event.preventDefault(); void comment(); } }} />
    <div className="mt-2 flex items-center justify-end gap-1.5">
      {pr.viewerCanUpdate && pr.state === "OPEN" && <button type="button" data-testid="pr-close-with-comment" disabled={pending !== null}
        className={cn(GHOST_XS, "h-7 px-2")} {...confirm.props("CLOSE", () => void closeWith())}>
        {pending === "CLOSE" ? t("closing") : confirm.isArmed("CLOSE") ? t("confirm_close") : t(text.trim() ? "close_with_comment" : "close")}
      </button>}
      {pr.viewerCanUpdate && pr.state === "CLOSED" && <button type="button" data-testid="pr-reopen-with-comment" disabled={pending !== null}
        className={cn(GHOST_XS, "h-7 px-2")} onClick={() => void reopenWith()}>
        {pending === "REOPEN" ? t("reopening") : t(text.trim() ? "reopen_with_comment" : "reopen")}
      </button>}
      <button type="submit" data-testid="pr-comment-send" disabled={!text.trim() || pending !== null} className={SUBMIT}>
        {pending === "NOTE" ? t("posting") : t("comment")}
      </button>
    </div>
  </form>;
}

function ReviewForm({ pr, notes, clearNotes, run, pending, close }: {
  pr: Detail; notes: LineNote[]; clearNotes: () => void; run: RunDecision; pending: string | null; close: () => void;
}) {
  const t = usePrText();
  const [text, setText] = useState("");
  const verdicts: Verdict[] = pr.viewerDidAuthor || pr.isDraft || pr.state !== "OPEN" ? ["COMMENT"] : ["COMMENT", "APPROVE", "REQUEST_CHANGES"];
  const [verdict, setVerdict] = useState<Verdict>("COMMENT");
  const ready = verdict === "APPROVE" || (verdict === "REQUEST_CHANGES" ? !!text.trim() : !!text.trim() || notes.length > 0);
  const submit = async () => {
    if (!ready) return;
    if (await run({ action: verdict, text, comments: notes })) { clearNotes(); setText(""); close(); }
  };
  return <form onSubmit={(event) => { event.preventDefault(); void submit(); }}>
    <textarea autoFocus rows={5} aria-label={t("review_summary")} value={text} maxLength={65536} data-testid="pr-composer-review"
      placeholder={t(verdict === "APPROVE" ? "summary_optional" : verdict === "REQUEST_CHANGES" ? "summary_required" : "summary_or_lines")}
      onChange={(event) => setText(event.target.value)} className={TEXTAREA} />
    {notes.length > 0 && <p className="mt-1.5 text-xs text-muted-foreground">{t("pending_lines", { count: notes.length })}</p>}
    <div className="mt-2 flex flex-wrap items-center justify-end gap-1.5">
      {verdicts.length > 1 && <Segmented value={verdict} onChange={setVerdict} label={t("verdict")} testId="pr-verdict"
        options={verdicts.map((value) => ({ value, label: t(`verdict_${value}`) }))} />}
      <span className="flex-1" />
      <button type="submit" data-testid="pr-review-send" disabled={!ready || pending !== null} className={SUBMIT}>
        {pending === verdict ? t("submitting") : t("submit_review")}
      </button>
    </div>
  </form>;
}

/**
 * The round button in the panel's corner: a comment on the pull request, or a
 * review that carries the line comments started on the Code tab.
 */
export function PullRequestComposer({ pr, notes, clearNotes, run, pending, openRequest }: {
  pr: Detail; notes: LineNote[]; clearNotes: () => void; run: RunDecision; pending: string | null;
  /** Bumped by "Finish review" to open the composer on the review. */
  openRequest: number;
}) {
  const t = usePrText();
  const { open, setOpen, box } = usePopover();
  const [mode, setMode] = useState<"comment" | "review">("comment");
  useEffect(() => {
    if (openRequest === 0) return;
    setMode("review");
    setOpen(true);
  }, [openRequest, setOpen]);
  const toggle = () => {
    if (!open) setMode(notes.length > 0 ? "review" : "comment");
    setOpen(!open);
  };
  return <div ref={box} className="absolute bottom-3 right-4 z-20">
    {open && <div role="dialog" aria-label={t("composer")} data-testid="pr-composer"
      className={cn(POPUP, "absolute bottom-full right-0 mb-2 w-[min(26rem,calc(100vw-3rem))] p-3")}>
      <div className="mb-3 flex items-center justify-between gap-2">
        <Segmented value={mode} onChange={setMode} label={t("composer_mode")} testId="pr-composer-mode"
          options={[{ value: "comment", label: t("mode_comment") },
            { value: "review", label: notes.length ? t("mode_review_count", { count: notes.length }) : t("mode_review") }]} />
        <div className="flex items-center gap-1">
          {mode === "review" && notes.length > 0 && <button type="button" aria-label={t("discard_lines")} title={t("discard_lines")}
            className={ICON_XS} onClick={clearNotes}><Trash2 className="h-3.5 w-3.5" /></button>}
          <button type="button" aria-label={t("close_composer")} className={ICON_XS} onClick={() => setOpen(false)}><X className="h-3.5 w-3.5" /></button>
        </div>
      </div>
      {mode === "comment"
        ? <CommentForm pr={pr} run={run} pending={pending} close={() => setOpen(false)} />
        : <ReviewForm pr={pr} notes={notes} clearNotes={clearNotes} run={run} pending={pending} close={() => setOpen(false)} />}
    </div>}
    <button type="button" data-testid="pr-composer-open" onClick={toggle}
      aria-label={notes.length ? t("review_pending", { count: notes.length }) : t("comment_on")}
      className="relative inline-flex h-9 w-9 items-center justify-center rounded-full border border-border bg-background/80 text-foreground shadow-float backdrop-blur hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
      <MessageSquare className="h-4 w-4" />
      {notes.length > 0 && <span aria-hidden className="absolute -right-1 -top-1 flex h-3.5 min-w-3.5 items-center justify-center rounded-full bg-accent px-1 text-[9px] font-semibold tabular-nums text-accent-foreground">{notes.length}</span>}
    </button>
  </div>;
}
