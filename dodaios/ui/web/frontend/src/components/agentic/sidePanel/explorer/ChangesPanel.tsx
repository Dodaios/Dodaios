import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ChevronDown, ChevronsDownUp, ChevronsUpDown, Columns2, FolderTree, GitBranch, GitPullRequest, List, RefreshCw, WrapText, X } from "lucide-react";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useIdeChatStore, usePanelWorkspace, type IdeWorkspace } from "@/store/ideChat";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { threadPanelWorkspace } from "@/store/panelWorkspace";
import { visibleChatItems } from "@/store/chatHistory";
import type { TimelineItem, TurnItem } from "@/components/agentchat/reduce";
import { useThreadChatStore } from "../../threads/threadModel";
import { editedFiles, folderName } from "../../threads/threadOverviewModel";
import { useTurnReview } from "../../threads/turnReview";
import { pullRequestsOf } from "../../threads/ThreadPullRequests";
import { useThreadGitHub } from "../../useSessionGitHub";
import { openLinkInIdeBrowser } from "../browser/ideBrowserLinks";
import { ExplorerPanel, useWorkspaceChanges } from "./ExplorerPanel";
import { recordedRows, workingRows, type ReviewRow } from "./reviewModel";
import { Counts, ReviewFile } from "./ReviewFile";
import { ReviewTree } from "./ReviewTree";

type Scope = "latest" | "selected" | "thread" | "working";
const EMPTY: TimelineItem[] = [];
const key = "ide_side_panel.changes_review.";

function Action({ label, run, active, children }: { label: string; run: () => void; active?: boolean; children: ReactNode }) {
  return <button type="button" aria-label={label} title={label} aria-pressed={active} onClick={run}
    className={cn("inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring [&>svg]:h-3.5 [&>svg]:w-3.5", active && "bg-secondary text-foreground")}>
    {children}
  </button>;
}

function Picker({ label, value, options, onChange }: {
  label: string; value: string; options: Map<string, string>; onChange: (id: string) => void;
}) {
  return <label title={options.get(value)} className="relative flex h-7 min-w-0 items-center gap-1 rounded-full px-2 text-xs font-medium hover:bg-muted focus-within:ring-2 focus-within:ring-ring">
    <span className="truncate">{options.get(value)}</span><ChevronDown className="h-3 w-3 shrink-0" />
    <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}
      className="absolute inset-0 w-full cursor-pointer bg-card text-foreground opacity-0">
      {[...options].map(([id, name]) => <option key={id} value={id}>{name}</option>)}
    </select>
  </label>;
}

function PullRequests({ session }: { session: string }) {
  const t = useT();
  const { status } = useThreadGitHub(session);
  const links = pullRequestsOf(status).filter((pr) => pr.url);
  if (!links.length) return null;
  const first = links[0];
  return <div className="flex items-center rounded-full bg-foreground text-background">
    <button type="button" title={first.repo + " #" + first.number + " · " + first.title}
      onClick={() => void openLinkInIdeBrowser(first.url)}
      className="inline-flex h-7 items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 text-xs font-medium hover:opacity-80 focus-visible:ring-2 focus-visible:ring-ring">
      <GitPullRequest className="h-3.5 w-3.5" />{t(key + "pr")}
    </button>
    {links.length > 1 && <Picker label={t("ide_threads.pull_requests")} value=""
      options={new Map([["", "+" + (links.length - 1)], ...links.map((pr): [string, string] => [pr.url, pr.repo + " #" + pr.number])])}
      onChange={(url) => { if (url) void openLinkInIdeBrowser(url); }} />}
  </div>;
}

export function ChangesPanel() {
  const t = useT();
  const workspace = usePanelWorkspace();
  const session = useIdeThreadsStore((s) => s.layout === "threads" ? s.selection.sessionId : null);
  const request = useTurnReview((s) => s.request);
  const active = request && request.session === session ? request : null;
  const [picked, setPicked] = useState(active);
  useEffect(() => {
    if (!request) return;
    setPicked(active);
    useTurnReview.setState({ request: null });
  }, [request, active]);
  useEffect(() => { setPicked((prev) => prev?.session === session ? prev : null); }, [session]);
  const choice = active ?? (picked?.session === session ? picked : null);
  const workspaces = useIdeChatStore((s) => s.workspaces);
  const target = choice?.target ?? session;
  const items = useThreadChatStore((s) => session && target === session && s.activeSessionId === session ? visibleChatItems(s) : EMPTY);
  const selectedProject = useMemo(() => choice?.folder
    ? threadPanelWorkspace(choice.folder, folderName(choice.folder), workspaces)
    : workspace, [choice, workspace, workspaces]);
  if (!selectedProject && !choice && !items.length) return <p className="p-3 text-xs text-muted-foreground">{t("ide_side_panel.explorer.no_workspace")}</p>;
  return <Review key={JSON.stringify([session, target, choice?.turn.id, selectedProject?.id, choice?.nonce])}
    project={selectedProject} items={items} session={target} selected={choice?.turn} compactAvailable={selectedProject?.id === workspace?.id && !!workspace} />;
}

function Review({ project, items, session, selected, compactAvailable }: {
  project: IdeWorkspace | null; items: TimelineItem[]; session: string | null; selected?: TurnItem; compactAvailable: boolean;
}) {
  const t = useT();
  const projects = useIdeChatStore((s) => s.workspaces);
  const others = useMemo(() => projects.filter((p) => p.folder && p.id !== project?.id)
    .map((p) => ({ id: p.id, name: p.name, path: p.folder })), [projects, project?.id]);
  const latest = useMemo(() => {
    for (let i = items.length - 1; i >= 0; i--) if (items[i].type === "turn") return items[i];
    return null;
  }, [items]);
  const lastEdits = useMemo(() => latest ? editedFiles([latest]) : [], [latest]);
  const [choice, setChoice] = useState<Scope | null>(selected ? "selected" : null);
  const scope = choice === "latest" && !latest && project ? "working"
    : choice ?? (lastEdits.length || !project ? "latest" : "working");
  const working = scope === "working";
  const [compact, setCompact] = useState(false);
  const { changes, error, refresh } = useWorkspaceChanges(working && !compact && project ? project.id : null, project?.path ?? "");
  const rows = useMemo(() => {
    if (working) return project && changes?.available ? workingRows(changes.files, project) : [];
    const edits = scope === "thread" ? editedFiles(items) : scope === "selected" && selected ? editedFiles([selected]) : lastEdits;
    return recordedRows(edits, project, others);
  }, [working, changes, project, scope, items, selected, lastEdits, others]);
  const [repository, setRepository] = useState("*");
  const [filter, setFilter] = useState("");
  const [wrap, setWrap] = useState(false);
  const [split, setSplit] = useState(false);
  const [tree, setTree] = useState<boolean>();
  const [small, setSmall] = useState(false);
  const [folded, setFolded] = useState<Set<string>>(new Set());
  const [revision, setRevision] = useState(0);
  const [active, setActive] = useState("");
  const host = useRef<HTMLElement>(null);
  const feed = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!host.current || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setSmall(entry.contentRect.width < 610));
    observer.observe(host.current);
    return () => observer.disconnect();
  }, []);
  const groups = new Map<string, string>();
  for (const row of rows) groups.set(row.project?.id ?? "", row.project?.name ?? t(key + "outside"));
  const repo = groups.has(repository) ? repository : "*";
  const visible = useMemo(() => rows.filter((row) => (repo === "*" || (row.project?.id ?? "") === repo)
    && row.path.toLowerCase().includes(filter.trim().toLowerCase())), [rows, repo, filter]);
  const totals = visible.reduce((n, row) => ({ added: n.added + (row.added ?? 0), removed: n.removed + (row.removed ?? 0) }), { added: 0, removed: 0 });
  const allFolded = visible.length > 0 && visible.every((row) => folded.has(row.id));
  const navigator = tree ?? !small;
  const fullTreeRoot = repo === "*" ? project : rows.find((row) => row.project?.id === repo)?.project ?? null;
  const scopes = new Map<string, string>();
  if (selected) scopes.set("selected", t(key + (selected.id === latest?.id ? "latest" : "selected")));
  if (latest && latest.id !== selected?.id) scopes.set("latest", t(key + "latest"));
  if (items.length) scopes.set("thread", t(key + "thread"));
  if (project) scopes.set("working", t(key + "working"));
  const toggle = (id: string, open: boolean) => setFolded((prev) => {
    const next = new Set(prev);
    if (open) next.delete(id); else next.add(id);
    return next;
  });
  const jump = (row: ReviewRow) => {
    toggle(row.id, true);
    setActive(row.id);
    if (small) setTree(false);
    const list = feed.current;
    const file = list && Array.from(list.children).find((node) => (node as HTMLElement).dataset.reviewPath === row.id);
    if (list && file) list.scrollTop += file.getBoundingClientRect().top - list.getBoundingClientRect().top;
  };
  const blank = working && !changes
    ? t(error ? "ide_side_panel.file.unavailable" : "ide_side_panel.explorer.loading")
    : working && !changes?.available ? changes?.reason || t("ide_side_panel.explorer.no_git")
    : filter ? t("ide_side_panel.explorer.no_match") : t(working ? "ide_side_panel.explorer.clean" : key + "empty");
  return <section ref={host} data-testid="changes-review" aria-label={t("ide_side_panel.tabs.changes")}
    className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden bg-background text-foreground">
    <div className="flex shrink-0 flex-wrap items-center gap-1.5 border-b border-border/70 bg-card px-2 py-2">
      {!compact && <div className="flex min-w-0 items-center rounded-full bg-secondary/70 pr-2">
        {groups.size > 1 ? <Picker label={t(key + "repository")} value={repo}
          options={new Map([["*", t(key + "projects")], ...groups])} onChange={setRepository} />
          : <span className="flex min-w-0 max-w-36 items-center gap-1 truncate pl-2 text-xs text-muted-foreground" title={project?.path}>
            {working && <GitBranch className="h-3.5 w-3.5 shrink-0" />}
            <span className="truncate">{working ? changes?.branch || project?.name : groups.values().next().value || project?.name}</span>
          </span>}
        <Picker label={t(key + "scope")} value={scope} options={scopes} onChange={(value) => {
          setChoice(value as Scope); setRepository("*"); setFilter(""); setActive(""); setFolded(new Set());
          if (feed.current) feed.current.scrollTop = 0;
        }} />
        {visible.length > 0 && <Counts {...totals} />}
      </div>}
      <div className="ml-auto flex flex-wrap items-center gap-1">
        {session && !session.startsWith("agent:") && <PullRequests session={session} />}
        {!compact && <div className="flex rounded-full bg-secondary/40">
          <Action label={t("ide_side_panel.explorer.refresh")} run={() => { refresh(); setRevision((n) => n + 1); }}><RefreshCw /></Action>
          {!small && <Action label={t(key + "wrap")} active={wrap} run={() => setWrap(!wrap)}><WrapText /></Action>}
          {!small && <Action label={t(key + "split")} active={split} run={() => setSplit(!split)}><Columns2 /></Action>}
          <Action label={t(key + (allFolded ? "expand" : "fold"))}
            run={() => setFolded(new Set(allFolded ? [] : visible.map((row) => row.id)))}>
            {allFolded ? <ChevronsUpDown /> : <ChevronsDownUp />}
          </Action>
        </div>}
        {compactAvailable && <Action label={t(key + "compact")} active={compact} run={() => setCompact(!compact)}><List /></Action>}
        {!compact && <Action label={t(key + "navigator")} active={navigator} run={() => setTree(!navigator)}><FolderTree /></Action>}
      </div>
    </div>
    {compact ? <div className="min-h-0 flex-1"><ExplorerPanel view="changes" /></div> : <>
      {!navigator && filter && <button type="button" onClick={() => setFilter("")}
        className="flex min-w-0 items-center gap-1 px-2 py-1 text-xs"><X className="h-3 w-3" /><span className="truncate">{filter}</span></button>}
      {working && changes && error && <p role="status" className="px-3 py-1 text-xs">{t(key + "stale")}</p>}
      <div className="relative flex min-h-0 flex-1">
        <div ref={feed} className="min-w-0 flex-1 overflow-y-auto overscroll-contain scrollbar-jarvis" data-testid="review-feed">
          {!visible.length && <p role="status" className="p-4 text-xs text-muted-foreground">{blank}</p>}
          {visible.map((row) => <ReviewFile key={scope + row.id} row={row} session={session} active={active === row.id}
            wrap={wrap || small} split={split && !small} refresh={revision} expanded={!folded.has(row.id)} toggle={() => toggle(row.id, folded.has(row.id))} />)}
          {working && changes?.truncated && <p className="p-3 text-xs text-muted-foreground">{t("ide_side_panel.explorer.truncated")}</p>}
        </div>
        {navigator && <div className={small ? "absolute inset-y-0 right-0 z-10 w-60 max-w-full shadow-xl" : "w-[29%] min-w-[190px] max-w-[320px]"}>
          <ReviewTree rows={visible} active={active} jump={jump} filter={filter} setFilter={setFilter}
            project={fullTreeRoot} refresh={revision} />
        </div>}
      </div>
    </>}
  </section>;
}
