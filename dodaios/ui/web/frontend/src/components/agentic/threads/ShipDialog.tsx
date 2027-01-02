import * as Dialog from "@radix-ui/react-dialog";
import { Check, CircleAlert, GitMerge, GitPullRequest, Loader2, LockKeyhole, ScanSearch, ShieldCheck, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { BrandedSelect } from "@/components/ui/select";
import { fill, useT, useUiLanguage } from "@/i18n";
import type { ProviderOption } from "@/store/agentChat";
import { errorKey, getDetail, keyOf, parseRef, type Detail } from "@/views/codeReview/api";
import { AgentMark } from "../AgentMark";
import { useThreadGitHub } from "../useSessionGitHub";
import { pullRequestsOf } from "./ThreadPullRequests";
import { roles, runShip, type Role, type ShipEvent, type Team } from "./shipApi";

const icons = { review: ScanSearch, security: ShieldCheck, privacy: LockKeyhole, approve: GitMerge };
const errors = new Set(["busy", "seat", "sensitive", "incomplete", "failed"]);
const success = new Set(["merged", "queued", "approved"]);

type Props = {
  initial: string;
  sessionId?: string;
  providers: ProviderOption[];
  close: () => void;
  draftFeedback: (text: string) => void;
};

export default function ShipDialog({ initial, sessionId, providers, close, draftFeedback }: Props) {
  const t = useT();
  const label = (key: string) => t("ide_threads.ship." + key);
  const language = useUiLanguage();
  const { status } = useThreadGitHub(sessionId);
  const requests = useMemo(() => pullRequestsOf(status).filter((pr) => ["open", "draft"].includes(pr.state)), [status]);
  const [input, setInput] = useState<string | null>(initial || null);
  const address = input ?? (requests[0] ? keyOf(requests[0]) : "");
  const ref = parseRef(address);
  const key = ref && keyOf(ref);
  const [loaded, setLoaded] = useState<Detail | null>(null);
  const [problem, setProblem] = useState("");
  const [refresh, setRefresh] = useState(0);
  const pr = loaded && keyOf(loaded) === key ? loaded : null;
  const [choices, setChoices] = useState<Partial<Team>>({});
  const [automatic, setAutomatic] = useState(true);
  const [events, setEvents] = useState<ShipEvent[]>([]);
  const [busy, setBusy] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const options = useMemo(() => providers.filter((p) => p.connected && p.ship_review).map((p) => ({
    value: p.id, label: p.label,
    icon: <AgentMark agent={p.agent!} label={p.label} variant="plain" size="sm" />,
  })), [providers]);
  const team = Object.fromEntries(roles.map((role, index) => [
    role, choices[role] ?? options[index % options.length]?.value ?? "",
  ])) as Team;
  const ready = roles.every((role) => options.some((option) => option.value === team[role]));
  const allowMerge = automatic && Boolean(pr && !pr.isDraft && !pr.isInMergeQueue && !pr.autoMergeRequest);
  const latest = events.at(-1);
  const cycle = events.map((event) => event.stage).lastIndexOf("reviewing");
  const round = events[cycle];
  const current = events.slice(Math.max(0, cycle));
  const stage = latest?.stage ?? "reading";
  const outcome = latest?.stage === "error" ? latest.code : "";
  const errorText = (code: string) => errors.has(code) ? label(code) : t("ide_review." + errorKey(new Error(code)));
  const runningStage = stage === "report" ? "reviewing" : stage === "decision" ? "deciding" : stage;

  useEffect(() => () => controller.current?.abort(), []);
  useEffect(() => {
    setLoaded(null);
    setProblem("");
    const target = key && parseRef(key);
    if (!target) return;
    let live = true;
    const timer = window.setTimeout(() => {
      getDetail(target, true).then((detail) => {
        if (!live) return;
        if (detail.state !== "OPEN" || detail.partial || keyOf(detail) !== key) setProblem("stale");
        else setLoaded(detail);
      }).catch((error) => { if (live) setProblem(errorKey(error)); });
    }, 220);
    return () => { live = false; window.clearTimeout(timer); };
  }, [key, refresh]);

  async function start() {
    if (!pr || !ready || controller.current) return;
    const owned = new AbortController();
    controller.current = owned;
    setInput(keyOf(pr));
    setChoices(team);
    setBusy(true);
    setEvents([]);
    try {
      await runShip(pr, team, language, allowMerge, owned.signal, (event) => setEvents((before) => [...before, event]));
    } catch {
      setEvents((before) => [...before, { stage: "error", code: owned.signal.aborted ? "stopped" : "failed" }]);
    } finally {
      setBusy(false);
      controller.current = null;
    }
  }

  function toDraft() {
    const notes = current.flatMap((event) => {
      if (event.stage === "report" && event.verdict === "block") return [label(event.role) + " — " + event.reason];
      if (event.stage === "decision") return [label("approve") + " — " + event.reason];
      return [];
    });
    draftFeedback([label("intro"), address + " · " + pr?.headRefOid, ...notes].join("\n"));
    close();
  }

  const started = busy || events.length > 0;
  return <Dialog.Root open onOpenChange={(open) => { if (!open && !busy) close(); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-[80] bg-background/70 backdrop-blur-sm" />
      <Dialog.Content data-testid="ship-dialog" className="fixed left-1/2 top-1/2 z-[90] flex max-h-[92dvh] w-[min(540px,calc(100vw-1.5rem))] -translate-x-1/2 -translate-y-1/2 flex-col rounded-2xl border border-border bg-popover text-popover-foreground shadow-float focus:outline-none">
        <div className="flex items-start gap-3 px-5 pb-4 pt-5">
          <div className="rounded-xl bg-accent/10 p-2.5 text-accent"><GitPullRequest size={20} /></div>
          <div className="min-w-0 flex-1">
            <Dialog.Title className="flex items-center gap-2 text-base font-semibold"><span className="font-mono text-accent">$ship</span>{label("title")}</Dialog.Title>
            <Dialog.Description className="mt-1 text-sm text-muted-foreground">{label("hint")}</Dialog.Description>
          </div>
          {!busy && <Dialog.Close aria-label={label("close")} className="rounded-md p-1 hover:bg-secondary"><X size={16} /></Dialog.Close>}
        </div>
        <div className="min-h-0 space-y-4 overflow-y-auto px-5 pb-4 text-sm">
          <div>
            {!started && <input
              className="h-9 w-full rounded-md border border-border-strong bg-background px-3 font-mono text-sm focus:outline-none focus:ring-2 focus:ring-ring"
              value={address} onChange={(e) => setInput(e.target.value)} list="ship-requests"
              aria-label={label("target")} placeholder={label("target")} spellCheck={false} autoComplete="off" />}
            <datalist id="ship-requests">{requests.map((item) => <option key={keyOf(item)} value={keyOf(item)}>{item.title}</option>)}</datalist>
            {pr && <div className="mt-2 flex min-w-0 flex-col gap-1">
              <div className="truncate font-medium" title={pr.title}>{started && <span className="text-muted-foreground">{address} · </span>}{pr.title}</div>
              <div className="flex min-w-0 items-center gap-2 font-mono text-xs text-muted-foreground">
                <span className="truncate">{pr.headRefName} → {pr.baseRefName}</span>
                <span>{pr.headRefOid.slice(0, 8)}</span>
                <span className="ml-auto text-success">+{pr.additions}</span><span className="text-destructive">−{pr.deletions}</span>
              </div>
            </div>}
            {!pr && key && !problem && <Loader2 size={16} className="mt-2 animate-spin" />}
            {problem && <div role="alert" className="mt-2 text-destructive">{errorText(problem)} <button className="underline" onClick={() => setRefresh((v) => v + 1)}>{t("ide_review.refresh")}</button></div>}
          </div>
          {started && <div role="status" className="flex items-center gap-2 rounded-lg bg-secondary px-3 py-2 font-medium">
            {busy ? <Loader2 size={16} className="shrink-0 animate-spin" /> : success.has(stage) ? <Check size={16} className="shrink-0 text-success" /> : <CircleAlert size={16} className="shrink-0 text-warning" />}
            <span>{round?.stage === "reviewing" && <span className="text-muted-foreground">{fill(label("round"), { count: round.round })} · </span>}
              {outcome === "stopped" ? label("stopped") : outcome ? errorText(outcome) : label(runningStage)}</span>
          </div>}
          {cycle > 0 && <details className="text-xs text-muted-foreground">
            <summary className="cursor-pointer">{label("history")}</summary>
            {events.slice(0, cycle).map((event, i) => "reason" in event &&
              <p key={i} className="mt-2 break-words"><strong>{label(event.stage === "report" ? event.role : "approve")}</strong> · {event.reason}</p>)}
          </details>}
          {!options.length ? <div role="alert" className="text-muted-foreground">{label("seat")}</div> :
            <div className="divide-y divide-border">
              {roles.map((role: Role) => {
                const Icon = icons[role];
                const answer = current.find((event) => event.stage === "report" ? event.role === role : event.stage === "decision" && role === "approve");
                const waiting = busy && !answer && (role === "approve" ? stage === "deciding" : runningStage === "reviewing");
                return <div key={role} className="py-2.5">
                  <div className="flex items-center gap-2">
                    <Icon size={16} className="shrink-0 text-muted-foreground" />
                    <span className="min-w-0 flex-1 font-medium">{label(role)}</span>
                    {started ? <>
                      <span className="truncate text-xs text-muted-foreground">{options.find((o) => o.value === team[role])?.label ?? team[role]}</span>
                      {waiting && <Loader2 size={15} className="shrink-0 animate-spin" />}
                      {answer?.stage === "report" && (answer.verdict === "pass" ? <Check className="text-success" size={16} aria-label={label("pass")} /> : <CircleAlert size={16} className="text-destructive" aria-label={label("block")} />)}
                    </> : <BrandedSelect value={team[role]} options={options} ariaLabel={label(role)} className="w-[54%] min-w-0"
                      onValueChange={(value) => setChoices((before) => ({ ...before, [role]: value }))} />}
                  </div>
                  {answer && "reason" in answer && <p className="mt-1.5 break-words pl-6 text-sm leading-relaxed text-foreground-secondary">{answer.reason}</p>}
                </div>;
              })}
            </div>}
          {!started && <div className="space-y-2">
            <label className="flex items-start gap-2 font-medium">
              <input type="checkbox" checked={allowMerge} disabled={!pr || pr.isDraft || !!pr.isInMergeQueue || !!pr.autoMergeRequest}
                onChange={(event) => setAutomatic(event.target.checked)} className="mt-0.5 accent-accent" />
              {label("automatic")}
            </label>
            <p className="text-xs leading-relaxed text-muted-foreground">{label("disclosure")}</p>
          </div>}
        </div>
        <div className="flex flex-wrap items-center justify-end gap-2 border-t border-border px-5 py-3">
          {busy ? <Button variant="outline" size="sm" disabled={stage === "merging"} onClick={() => controller.current?.abort()}>{t("ide_review.stop")}</Button> : started ? <>
            {!success.has(stage) && <Button variant="ghost" size="sm" onClick={() => { setEvents([]); setLoaded(null); setRefresh((v) => v + 1); }}>{t("ide_review.retry")}</Button>}
            {["feedback", "limit"].includes(stage) && <Button size="sm" onClick={toDraft}>{label("draft")}</Button>}
            <Button variant="outline" size="sm" onClick={close}>{label("close")}</Button>
          </> : <>
            <Button variant="ghost" size="sm" onClick={close}>{t("ide_review.cancel")}</Button>
            <Button size="sm" disabled={!pr || !ready} onClick={() => void start()}>{label(allowMerge ? "launch" : "only")}</Button>
          </>}
        </div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
