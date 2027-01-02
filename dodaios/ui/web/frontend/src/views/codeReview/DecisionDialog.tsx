import { BrandedSelect } from "@/components/ui/select";
import * as Dialog from "@radix-ui/react-dialog";
import { useState } from "react";
import { errorKey, keyOf, submit, urlOf, useText, type Detail, type LineNote } from "./api";

export function DecisionDialog({ pr, initial, label, notes, close, completed }: {
  pr: Detail; initial: string; label: string; notes: LineNote[]; close: () => void; completed: (review: boolean) => void;
}) {
  const t = useText();
  const [action, choose] = useState(initial);
  const [text, setText] = useState(initial === "TITLE" ? pr.title : initial === "REMOVE_LABEL" ? label : "");
  const [error, fail] = useState("");
  const [busy, setBusy] = useState(false);
  const repo = pr.repository;
  const methods = [repo.squashMergeAllowed && "SQUASH", repo.mergeCommitAllowed && "MERGE", repo.rebaseMergeAllowed && "REBASE"].filter(Boolean) as string[];
  const [method, select] = useState(methods[0]);
  const review = ["COMMENT", "APPROVE", "REQUEST_CHANGES"].includes(action);
  const required = action === "REVIEWER" || action === "ADD_LABEL" || action === "TITLE" || action === "REQUEST_CHANGES" || (action === "COMMENT" && !notes.length);
  const blocked = busy || (required && !text.trim()) || (action === "ENABLE" && !method) || error === "stale";
  async function send() {
    if (blocked) return;
    setBusy(true);
    fail("");
    try {
      await submit(pr, { action, text, method: action === "ENABLE" ? method : undefined, comments: review ? notes : [] });
      completed(review);
    } catch (reason) { fail(errorKey(reason)); setBusy(false); }
  }
  return <Dialog.Root open onOpenChange={(open) => { if (!open && !busy) close(); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-[100] bg-scrim/40"/>
      <Dialog.Content className="cr-modal fixed left-1/2 top-1/2 z-[101] max-h-[85vh] w-[min(460px,92vw)] -translate-x-1/2 -translate-y-1/2 space-y-4 overflow-auto rounded-2xl border border-border bg-popover p-5 text-sm text-popover-foreground shadow-xl">
        <Dialog.Title className="text-base font-semibold">{t(review ? "review" : action)}</Dialog.Title>
        <Dialog.Description className="break-all text-muted-foreground">{keyOf(pr)} · {pr.headRefOid.slice(0, 8)} · {pr.headRefName} → {pr.baseRefName}</Dialog.Description>
        {action === "copy" && <input readOnly className="cr-input" onFocus={(e) => e.target.select()} value={urlOf(pr)}/>}
        {review && <BrandedSelect className="cr-input" ariaLabel={t("review")} value={action}
          onValueChange={choose} disabled={busy} options={[
            { value: "COMMENT", label: t("COMMENT") },
            ...(!pr.viewerDidAuthor && !pr.isDraft ? [
              { value: "APPROVE", label: t("APPROVE") },
              { value: "REQUEST_CHANGES", label: t("REQUEST_CHANGES") },
            ] : []),
          ]} />}
        {review && notes.map((n) => <p key={n.path + n.side + n.line} className="break-words rounded bg-muted p-2"><strong>{n.path}:{n.line}</strong> {n.body}</p>)}
        {action === "REMOVE_LABEL" && <strong>{text}</strong>}
        {(action === "ADD_LABEL" || action === "REVIEWER") && <>
          <input className="cr-input" aria-label={t(action)} placeholder={t(action === "REVIEWER" ? "login" : "labels")}
            list={action === "ADD_LABEL" ? "cr-labels" : undefined} value={text} onChange={(e) => setText(e.target.value)} disabled={busy}/>
          <datalist id="cr-labels">{pr.repository.labels?.nodes.filter((l) => !pr.labels.nodes.some((old) => old.name === l.name)).map((l) => <option key={l.name} value={l.name}/>)}</datalist>
        </>}
        {action === "ENABLE" && <>
          <p>{t("warning")}</p>
          <BrandedSelect className="cr-input" value={method} onValueChange={select}
            disabled={busy} ariaLabel={t("auto")} options={methods.map(m => ({ value: m, label: m }))} />
        </>}
        {(review || action === "TITLE") && <textarea className="cr-input" rows={review ? 5 : 2}
          aria-label={t(review ? "COMMENT" : "title")} placeholder={t("COMMENT")} maxLength={action === "TITLE" ? 256 : 65536}
          value={text} onChange={(e) => setText(e.target.value)} disabled={busy}/>}
        {error && <p role="alert" className="text-destructive">{t(error)}</p>}
        <div className="flex flex-wrap justify-end gap-3">
          <button className="cr-button" disabled={busy} onClick={close}>{t("cancel")}</button>
          {action !== "copy" && <button className="cr-button cr-primary" disabled={blocked} onClick={() => void send()}>{t("submit")} · {t(action)}</button>}
        </div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
