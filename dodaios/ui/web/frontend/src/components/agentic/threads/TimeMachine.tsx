import * as Dialog from "@radix-ui/react-dialog";
import { ArrowLeft, ArrowRight, CheckCircle2, Copy, FileCode2, History, Loader2, RotateCcw, RotateCw, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import type { NoticeItem, TurnItem } from "@/components/agentchat/reduce";
import { Button } from "@/components/ui/button";
import { BrandedSelect } from "@/components/ui/select";
import { fill, useT, useUiLanguage } from "@/i18n";
import { nameFiles } from "@/lib/checkpointApi";
import { changeApi, type Changes, type ChangeFile, type Conflict, type Review } from "@/lib/turnChanges";
import { robustCopy } from "@/lib/clipboard";
import { cn } from "@/lib/utils";
import { RevertTurnButton, TurnDiffButton } from "./threadMessageActions";

type Props = { sessionId: string; turn: TurnItem; disabled?: boolean; /** The changed-files card's plain "Undo". */ asUndo?: boolean };

export function TimeMachine({ sessionId, turn, disabled, asUndo }: Props) {
  const t = useT();
  const checkpoint = turn.checkpoint;
  if (checkpoint && !checkpoint.paired) return <>
    <TurnDiffButton sessionId={sessionId} turnId={turn.id} />
    <RevertTurnButton sessionId={sessionId} turnId={turn.id} filesChanged={checkpoint.filesChanged} disabled={disabled} />
  </>;
  if (!checkpoint) return <span tabIndex={0} title={t("thread_turn.time_missing")} aria-label={t("thread_turn.time_missing")}
    className="p-1 text-muted-foreground/60"><History className="h-3.5 w-3.5" /></span>;
  return <TimeDialog sessionId={sessionId} turnId={turn.id} disabled={disabled} asUndo={asUndo} />;
}

type Target = { sessionId: string; turnId: string; disabled?: boolean; action?: string; redo?: boolean; asUndo?: boolean };

export function TimeMachineNotice({ item, sessionId, disabled }: {
  item: NoticeItem; sessionId: string | null; disabled?: boolean;
}) {
  const t = useT();
  const { turn_id, action, redo, count, file } = item.data;
  if (!sessionId || sessionId.startsWith("agent:") || typeof turn_id !== "string" ||
      typeof action !== "string" || !/^\d{19}-[01]$/.test(action) || typeof redo !== "boolean") return null;
  return <div data-testid="turn-edit-notice" role="note" className="flex flex-wrap items-center justify-center gap-2 text-xs text-muted-foreground">
    <CheckCircle2 aria-hidden className="h-3.5 w-3.5 text-success" />
    <span>{redo ? t("thread_turn.time_undone") : t("thread_turn.time_redone")}</span>
    <code className="max-w-[65%] truncate">{typeof file === "string" && file ? file :
      fill(t("thread_turn.time_file_count"), { count: String(count) })}</code>
    <TimeDialog sessionId={sessionId} turnId={turn_id} action={action} redo={redo} disabled={disabled} />
  </div>;
}

function TimeDialog(target: Target) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [writing, setWriting] = useState(false);
  return <Dialog.Root open={open} onOpenChange={(value) => { if (!writing) setOpen(value); }}>
    <Dialog.Trigger asChild>
      {target.asUndo && !target.action ? <button type="button" data-testid="thread-changed-files-undo"
        className="shrink-0 rounded-sm text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">{t("thread_turn.undo")}</button>
        : <button type="button" className={cn("inline-flex shrink-0 items-center gap-1.5 rounded-md px-2 py-1 text-xs font-medium text-foreground-secondary hover:bg-secondary focus-visible:ring-2 focus-visible:ring-ring", target.action && "border border-border")}
          data-testid={target.action ? "turn-edit-review" : "turn-time-machine"}>
          {target.action ? target.redo
            ? <><RotateCw className="h-3.5 w-3.5" />{t("thread_turn.time_redo")}</>
            : <><RotateCcw className="h-3.5 w-3.5" />{t("thread_turn.time_undo")}</>
            : <><History className="h-3.5 w-3.5" />{t("thread_turn.time_title")}</>}
        </button>}
    </Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-50 bg-scrim/50 backdrop-blur-[2px]" />
      <Dialog.Content className="fixed left-1/2 top-1/2 z-50 flex max-h-[88dvh] w-[min(830px,calc(100vw-1.5rem))] -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-xl border border-border bg-popover text-popover-foreground shadow-float focus:outline-none">
        <Machine key={target.sessionId} {...target} writing={writing} setWriting={setWriting} />
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}

const errorKeys = new Set(["stale", "busy", "readonly", "history", "unsupported", "partial"]);
function failure(error: unknown) {
  return error instanceof Error && errorKeys.has(error.message) ? error.message : "failed";
}

function Machine({ sessionId, turnId, action: initialAction, disabled, writing, setWriting }: Target & { writing: boolean; setWriting: (value: boolean) => void }) {
  const t = useT();
  const locale = useUiLanguage();
  const api = useMemo(() => changeApi(sessionId, turnId), [sessionId, turnId]);
  const [source, setSource] = useState(initialAction ?? "turn");
  const [copied, setCopied] = useState(false);
  const [data, setData] = useState<Changes>();
  const [picked, setPicked] = useState<string[]>([]);
  const [review, setReview] = useState<Review>();
  const [decisions, setDecisions] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const busy = pending || writing;
  const unresolved = review?.conflicts.some((conflict) => !decisions[conflict.key]);
  const resolving = !!review?.conflicts.length;
  const redo = data?.redo;
  const action = redo ? t("thread_turn.time_redo") : t("thread_turn.time_undo");

  useEffect(() => {
    let active = true;
    setError("");
    setData(undefined);
    setPending(true);
    void api.load(source).then(async (changes) => {
      if (!active) return;
      setData(changes);
      const selected = source === "turn" ? [] : changes.files.flatMap((file) => file.edits.map((edit) => edit.key));
      setPicked(selected);
      if (initialAction === source && selected.length) {
        const proposed = await api.preview({ source, selected, decisions: {} });
        if (active) setReview(proposed);
      }
    }).catch((reason) => { if (active) setError(failure(reason)); })
      .finally(() => { if (active) setPending(false); });
    return () => { active = false; };
  }, [api, source, initialAction]);

  function back() {
    setCopied(false);
    setError("");
    setReview(undefined);
    setDecisions({});
    setSaved("");
  }

  async function preview() {
    setPending(true);
    setError("");
    try {
      setReview(await api.preview({ source, selected: picked, decisions, state: review?.state }));
    } catch (reason) {
      back();
      setError(failure(reason));
    } finally {
      setPending(false);
    }
  }

  async function apply() {
    if (!review?.token || disabled || busy) return;
    setWriting(true);
    try {
      const result = await api.apply({ source, selected: picked, decisions, state: review.state }, review.token);
      setSaved(result.action);
    } catch (reason) {
      back();
      setError(failure(reason));
    } finally {
      setWriting(false);
    }
  }

  const step = saved ? t("thread_turn.time_saved") : resolving ? t("thread_turn.time_conflict")
    : review ? t("thread_turn.time_effect") : t("thread_turn.time_select");
  return <>
    <header className="flex items-start gap-3 border-b border-border p-5">
      <span className="mt-0.5 rounded-lg border border-border bg-secondary p-2"><History className="h-5 w-5" /></span>
      <div className="min-w-0 flex-1">
        <Dialog.Title className="text-base font-semibold text-foreground-strong">{t("thread_turn.time_title")}</Dialog.Title>
        <Dialog.Description className="mt-1 text-sm text-muted-foreground">{step}</Dialog.Description>
      </div>
      <Dialog.Close asChild><Button disabled={writing} size="icon" variant="ghost" aria-label={t("thread_turn.turn_diff_close")}><X /></Button></Dialog.Close>
    </header>
    <div key={step} className="min-h-0 space-y-4 overflow-auto p-5 scrollbar-jarvis" aria-busy={busy}>
      {error && <p role="alert" className="rounded-lg border border-destructive/30 bg-destructive/10 p-3 text-sm text-destructive">{t(`thread_turn.time_${error}`)}</p>}
      {busy && <Loader2 className="h-4 w-4 animate-spin" />}
      {data && !review && <>
        {data.actions.length > 0 && <BrandedSelect
          ariaLabel={t("thread_turn.time_history_label")} className="w-full max-w-sm"
          value={source} disabled={busy} onValueChange={(value) => { back(); setSource(value); }}
          options={[
            { value: "turn", label: t("thread_turn.time_original") },
            ...data.actions.map((op) => ({
              value: op.id,
              label: `${op.redo ? t("thread_turn.time_redo") : t("thread_turn.time_undo")} · ${new Date(op.time).toLocaleString(locale)}`,
            })),
          ]}
        />}
        {!!data.left_out?.length && <p role="note" className="break-words text-sm text-muted-foreground">{fill(t("ide_threads.not_shown"), { files: nameFiles(data.left_out) })}</p>}
        {!data.files.length && <p className="text-sm text-muted-foreground">{t("thread_turn.turn_diff_empty")}</p>}
        {data.files.map((file) => <FileSelection key={file.path} file={file} picked={picked} disabled={busy}
          toggle={(keys, on) => setPicked((prev) => on ? [...new Set([...prev, ...keys])] : prev.filter((key) => !keys.includes(key)))} />)}
      </>}
      {review && <>
        {saved && <p role="status" className="flex items-center gap-2 text-sm font-medium text-success"><CheckCircle2 className="h-4 w-4" />{t("thread_turn.time_reversible")}</p>}
        {review.conflicts.map((item) => <Resolve key={item.key} item={item} value={decisions[item.key]} disabled={busy}
          decide={(value) => setDecisions((prev) => ({ ...prev, [item.key]: value }))} />)}
        {!resolving && !review.files.length && <p className="text-sm text-muted-foreground">{t("thread_turn.time_noop")}</p>}
        {!resolving && review.files.some((file) => file.patch) &&
          <Button size="sm" variant="outline" disabled={busy} onClick={() => {
            void robustCopy(review.files.map((file) => file.patch).join("")).then(setCopied);
          }}><Copy />{copied ? t("thread_turn.turn_diff_copied") : t("thread_turn.turn_diff_copy_patch")}</Button>}
        {!resolving && review.files.map((file) => <section key={file.path} className="overflow-hidden rounded-lg border border-border" data-testid="time-effect">
          <FileHeader {...file} />
          <pre className="overflow-auto bg-card py-2 font-mono text-xs leading-6">{file.patch.split("\n").slice(2, -1).map((line, i) =>
            <div key={i} className={cn("px-4", line.startsWith("+") ? "bg-success/10 text-success" : line.startsWith("-") ? "bg-destructive/10 text-destructive" : "text-muted-foreground")}>{line}</div>)}</pre>
        </section>)}
      </>}
    </div>
    <footer className="flex flex-wrap items-center justify-end gap-2 border-t border-border px-5 py-4">
      {!review && data && <span className="mr-auto text-xs text-muted-foreground">{fill(t("thread_turn.time_count"), { count: String(picked.length) })}</span>}
      {review && !saved && <Button variant="ghost" size="sm" className="mr-auto" disabled={busy} onClick={back}><ArrowLeft />{t("thread_turn.time_back")}</Button>}
      <Dialog.Close asChild><Button variant="outline" size="sm" disabled={writing}>{saved ? t("thread_turn.turn_diff_close") : t("thread_turn.revert_cancel")}</Button></Dialog.Close>
      {saved ? <Button size="sm" onClick={() => { back(); setSource(saved); }}>
        {redo ? <RotateCcw /> : <RotateCw />}{redo ? t("thread_turn.time_undo") : t("thread_turn.time_redo")}
      </Button> : !review || resolving ?
        <Button size="sm" disabled={busy || !picked.length || unresolved} onClick={() => void preview()}>{t("thread_turn.time_preview")}<ArrowRight /></Button> :
        <Button size="sm" disabled={disabled || busy || !review.token} onClick={() => void apply()}>{redo ? <RotateCw /> : <RotateCcw />}{disabled ? t("thread_turn.time_busy") : action}</Button>}
    </footer>
  </>;
}

function FileHeader({ path, created, deleted }: { path: string; created: boolean; deleted: boolean }) {
  const t = useT();
  return <div className="flex min-w-0 flex-1 items-center gap-2 bg-secondary/60 px-3 py-2.5 text-sm font-medium">
    <FileCode2 className="h-4 w-4 shrink-0 text-muted-foreground" />
    <span className="break-all font-mono text-xs">{path}</span>
    {created !== deleted && <span className="ml-auto text-xs">{created ? t("thread_turn.time_created") : t("thread_turn.time_deleted")}</span>}
  </div>;
}

function FileSelection({ file, picked, disabled, toggle }: {
  file: ChangeFile; picked: string[]; disabled: boolean; toggle: (keys: string[], on: boolean) => void;
}) {
  const t = useT();
  const keys = file.edits.map((edit) => edit.key);
  const selected = new Set(picked);
  const all = keys.every((key) => selected.has(key));
  return <section className="overflow-hidden rounded-lg border border-border bg-card">
    <label className="flex items-center bg-secondary/60 pl-3">
      {!!keys.length && <input type="checkbox" className="h-4 w-4 accent-primary" disabled={disabled} checked={all}
        ref={(input) => { if (input) input.indeterminate = !all && keys.some((key) => selected.has(key)); }}
        onChange={(event) => toggle(keys, event.target.checked)} />}
      <FileHeader {...file} />
      {!!keys.length && <span aria-hidden className="shrink-0 pr-3 text-xs tabular-nums text-muted-foreground">
        {keys.filter((key) => selected.has(key)).length} / {keys.length}
      </span>}
    </label>
    {file.blocked && <p className="p-3 text-sm text-muted-foreground">{t("thread_turn.time_unsupported")}</p>}
    {file.edits.map((edit) => <label key={edit.key} className="flex cursor-pointer items-center gap-3 border-t border-border px-3 py-2 hover:bg-secondary/40">
      <input type="checkbox" checked={selected.has(edit.key)} className="h-4 w-4 shrink-0 accent-primary" disabled={disabled}
        aria-label={fill(t("thread_turn.time_line"), { file: file.path, line: String((edit.added ? edit.new : edit.old) + 1) })}
        onChange={(event) => toggle([edit.key], event.target.checked)} />
      <span className="min-w-0 flex-1 overflow-x-auto font-mono text-xs leading-6">
        {edit.context && <DiffLine number={edit.new} text={edit.context} sign=" " />}
        {edit.removed && <DiffLine number={edit.old + 1} text={edit.removed} sign="−" />}
        {edit.added && <DiffLine number={edit.new + 1} text={edit.added} sign="+" />}
        {!edit.added && !edit.removed && t("thread_turn.time_empty")}
      </span>
    </label>)}
  </section>;
}

function DiffLine({ number, text, sign }: { number: number; text: string; sign: string }) {
  return <span className={cn("flex w-max min-w-full gap-3 whitespace-pre rounded-sm pr-3",
    sign === "+" ? "bg-success/10 text-success" : sign === "−" ? "bg-destructive/10 text-destructive" : "text-muted-foreground")}>
    <span className="w-9 shrink-0 select-none text-right tabular-nums text-muted-foreground">{number}</span>
    <span>{sign}</span>{text.replace(/\r?\n$/, "")}
  </span>;
}

function Resolve({ item, value, decide, disabled }: {
  item: Conflict; value?: string; decide: (value: string) => void; disabled: boolean;
}) {
  const t = useT();
  const editing = value?.startsWith("edit:");
  return <section className="overflow-hidden rounded-lg border border-border bg-card">
    <div className="break-all border-b border-border bg-secondary/60 px-4 py-2.5 font-mono text-xs">{item.path} · {item.start + 1}</div>
    <div className="space-y-3 p-4">
      {item.manual && <p className="text-sm">{t("thread_turn.time_ambiguous")}</p>}
      <div className="grid gap-3 sm:grid-cols-2">
        {(["keep", "restore"] as const).map((choice) => {
          if (item.manual && choice === "restore") return null;
          const text = choice === "keep" ? item.current : item.restore;
          return <label key={choice} className={cn("min-w-0 cursor-pointer rounded-md border p-3", value === choice ? "border-foreground" : "border-border", item.manual && "sm:col-span-2")}>
            <span className="flex items-center gap-2 text-sm font-medium"><input type="radio" name={item.key} checked={value === choice} disabled={disabled}
              onChange={() => decide(choice)} />{choice === "keep" ? t("thread_turn.time_keep") : t("thread_turn.time_restore")}</span>
            <pre className="mt-2 max-h-44 overflow-auto font-mono text-xs leading-5">{text === null ? t("thread_turn.time_absent") : text || t("thread_turn.time_empty")}</pre>
          </label>;
        })}
      </div>
      <label className="flex items-center gap-2 text-sm"><input type="radio" name={item.key} checked={!!editing} disabled={disabled}
        onChange={() => decide("edit:" + (item.current ?? ""))} />{t("thread_turn.time_edit")}</label>
      {editing && <textarea aria-label={t("thread_turn.time_edit")} disabled={disabled} value={value?.slice(5)} rows={item.manual ? 8 : 3}
        className="w-full rounded-md border border-border bg-background p-3 font-mono text-sm" onChange={(event) => decide("edit:" + event.target.value)} />}
    </div>
  </section>;
}
