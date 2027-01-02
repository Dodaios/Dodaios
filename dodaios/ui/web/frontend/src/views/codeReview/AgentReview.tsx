import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ArrowUpRight, GitBranch, LoaderCircle } from "lucide-react";
import { BrandedSelect } from "@/components/ui/select";
import { ReviewMark } from "./ReviewMark";
import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import { useSessionGitHubPane, useThreadGitHub } from "@/components/agentic/useSessionGitHub";
import { useUiLanguage } from "@/i18n";
import { cn } from "@/lib/utils";
import { getDetail, keyOf, useText, type Check, type Ref, type Row } from "./api";
import { fetchWork, useLabels, type Card } from "./agentWork";
import { CheckList, CommitList, Count, LocalFiles, MainStatus, Tabs, type Section } from "./ReviewParts";
import { PullRequest } from "./PullRequest";

export function AgentItem({ card, selected, pick, link }: {
  card: Card; selected: boolean; pick: () => void; link?: Ref;
}) {
  const t = useLabels();
  const lang = useUiLanguage();
  return <button type="button" className={cn("cr-item", selected && "bg-secondary")} onClick={pick} aria-current={selected || undefined}>
    <span className="flex items-center gap-2 text-sm text-muted-foreground">
      <ReviewMark agent={card.mark} label={card.agent}/>
      <span className="truncate">{card.agent}</span>
      {link && <span className="shrink-0">#{link.number}</span>}
      <time className="ml-auto shrink-0">{card.time ? new Date(card.time).toLocaleDateString(lang, { month: "short", day: "numeric" }) : ""}</time>
    </span>
    <span className="line-clamp-2 text-[14px] font-medium leading-5 [overflow-wrap:anywhere]">{card.title || t("untitled")}</span>
  </button>;
}

export function AgentReview({ connected, card, related, back, refresh, pins, togglePin }: {
  connected: boolean; card: Card; related: Row[]; back: () => void; refresh: () => void; pins: string[]; togglePin: (key: string) => void;
}) {
  const t = useLabels();
  const label = useText();
  const [section, change] = useState<Section>("summary");
  const [choice, choose] = useState<string>();
  const thread = useThreadGitHub(connected ? card.thread : undefined);
  const terminal = useSessionGitHubPane(connected ? card.workspace : undefined, card.paneKey);
  const { status, pending } = card.thread ? thread : terminal;
  const owned = [status, ...status?.others ?? []].filter((s) => s?.owned);
  const branch = owned.find((s) => s?.branch)?.branch ?? "";
  const pulls = new Map<string, Ref>();
  for (const ref of connected ? [...related, ...card.pulls] : []) pulls.set(keyOf(ref), ref);
  for (const s of connected ? owned : []) if (s?.number && s.published && s.repo) {
    const ref = { repo: s.repo, number: s.number };
    pulls.set(keyOf(ref), ref);
  }
  const first = [...pulls.values()][0];
  const selected = choice === "local" ? undefined : pulls.get(choice ?? "") ?? first;
  const work = useQuery({ queryKey: ["code-review", "work", card.id, branch],
    queryFn: () => fetchWork(card, branch), retry: false, refetchInterval: selected ? false : 30_000, refetchOnWindowFocus: false });
  const pr = useQuery({ queryKey: ["code-review", "agent-pr", card.id, selected && keyOf(selected)],
    queryFn: () => getDetail(selected!), enabled: Boolean(selected), staleTime: 30_000, retry: false, refetchOnWindowFocus: false });
  const local = work.data ?? {};
  const commits = local.commits ?? [];
  const files = [...local.files ?? [], ...local.pending ?? []];
  const gate = useQuery({
    queryKey: ["code-review", "gate", card.id],
    queryFn: async () => {
      const query = card.thread ? "thread-done-gate?session_id=" + encodeURIComponent(card.thread)
        : "done-gate?workspace_id=" + encodeURIComponent(card.workspace!);
      const response = await fetch("/api/agentic-ide/git/" + query);
      if (!response.ok) return null;
      const verdict = (await response.json()).panes?.[card.paneKey || "thread"];
      return verdict?.matched === "session" ? verdict.verdict : null;
    }, retry: false, enabled: !selected || pr.isError, refetchInterval: 30_000,
  });
  const checks: Check[] = [...local.checks ?? []];
  if (gate.data) checks.push({ name: t("gate"), state: gate.data === "DONE" ? "SUCCESS" : gate.data === "FIX" ? "FAILURE" : "PENDING" });
  const controls = <div className="cr-source">
    <ReviewMark agent={card.mark} label={card.agent}/>
    <span className="truncate font-medium">{card.agent}{card.model && " · " + card.model}</span>
    {first && <BrandedSelect className="cr-source-switch max-w-[46%] truncate rounded-lg bg-secondary px-2 py-1.5"
      ariaLabel={t("source")} value={selected ? keyOf(selected) : "local"} onValueChange={choose}
      options={[
        ...[...pulls.values()].map((item) => ({ value: keyOf(item), label: item.repo + " #" + item.number })),
        { value: "local", label: t("workspace") },
      ]}/>}

    {card.thread && <button className="cr-button ml-auto" onClick={() => openCodingThread(card.thread!)}>{label("thread")}<ArrowUpRight size={15}/></button>}
  </div>;
  if (selected && pr.data) return <>
    {controls}
    <PullRequest key={keyOf(pr.data) + pr.data.headRefOid + pr.data.baseRefOid} pr={pr.data} back={back}
      pinned={pins.includes(keyOf(pr.data))} togglePin={() => togglePin(keyOf(pr.data!))} refresh={refresh}
      work={local} />
  </>;
  const checking = Boolean(selected && pr.isLoading) || work.isLoading;
  const known = !pending && status?.available && status.owned;
  const brief = card.description || commits[0]?.messageHeadline;
  return <>
    {controls}
    <div className="cr-heading">
      <button className="cr-icon cr-back" aria-label={label("back")} onClick={back}><ArrowLeft size={17}/></button>
      <h2>{card.title || t("untitled")}</h2>
      {(work.isFetching || pr.isFetching || pending) && <LoaderCircle size={16} className="animate-spin"/>}
    </div>
    <MainStatus remote={connected && Boolean(first || local.repo)} checking={checking} local={local.localMain} github={local.githubMain} pr={first?.number ?? (known ? null : undefined)}/>
    <Tabs active={section} change={change} commits={checking ? undefined : commits.length} files={checking ? undefined : files.length} checks={checking || gate.isLoading ? undefined : checks.length}>
      {files.length > 0 && <Count added={files.reduce((n, f) => n + (f.added ?? 0), 0)} removed={files.reduce((n, f) => n + (f.removed ?? 0), 0)}/>}
    </Tabs>
    <div className="cr-scroll">
      {pr.isError && <p className="cr-empty">{t("offlinePR")} <button className="cr-link" onClick={refresh}>{label("retry")}</button></p>}
      {work.isError && <p role="alert" className="cr-empty">{label("failed")} <button className="cr-link" onClick={refresh}>{label("retry")}</button></p>}
      {section === "summary" && <div className="cr-local">
        {brief && <><h3>{t("description")}</h3><p>{brief}</p></>}
        {(local.branch || branch) && <p className="mt-4 flex items-center gap-2 break-all"><GitBranch size={16}/>{local.branch || branch}</p>}
        {commits.length > 0 && <><h3>{t("commits")}</h3><CommitList commits={commits.slice(0, 3)} folder={card.folder}/></>}
        {checks.length > 0 && <><h3>{t("checks")}</h3><CheckList checks={checks.slice(-3)}/></>}
        {local.pending?.length ? <button className="cr-button mt-5" onClick={() => change("changes")}>{t("uncommitted")} · {local.pending.length}</button> : null}
      </div>}
      {section === "commits" && <CommitList commits={commits} folder={card.folder} more={local.partial}/>}
      {section === "checks" && <CheckList checks={checks}/>}
      {section === "changes" && <LocalFiles work={local} card={card}/>}
    </div>
  </>;
}
