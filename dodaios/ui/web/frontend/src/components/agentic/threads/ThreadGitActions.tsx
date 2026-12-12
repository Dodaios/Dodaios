import { useEffect, useRef, useState } from "react";
import { ArrowDownToLine, CloudUpload, FolderGit2, GitBranch, GitCommitHorizontal, GitPullRequest, Loader2, RefreshCw } from "lucide-react";
import { fill, useT } from "@/i18n";
import { openPullRequest, prepareGit, type GitRepoInfo } from "@/lib/gitApi";
import { openSafeHttpUrl } from "@/lib/openExternal";
import { useEventStore } from "@/store/events";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { folderViewId } from "@/store/panelWorkspace";
import { scmApi, type ScmStatus } from "../sidePanel/git/scm/scmApi";
import { CommitFiles, initialSelection } from "./CommitFiles";
import { CaptionButton, CaptionDialog, field, quiet, submit } from "./CaptionButton";
import { ThreadMenuItem, ThreadMenuSeparator } from "./ThreadPopover";

type Operation = "init" | "commit" | "both" | "push" | "pull" | "pr" | "all";

interface Props {
  folder: string;
  info: GitRepoInfo | null;
  refresh: () => void;
  locked: boolean;
}

const icons = { init: FolderGit2, commit: GitCommitHorizontal, both: CloudUpload, push: CloudUpload, pull: ArrowDownToLine, pr: GitPullRequest, all: GitPullRequest };

function useLabels() {
  const t = useT();
  return {
    init: t("ide_git.init"), commit: t("ide_side_panel.git.scm.commit"), both: t("ide_threads.toolbar.both"),
    push: t("ide_git.push"), pull: t("ide_side_panel.git.scm.pull"), pr: t("ide_git.pull_request"), all: t("ide_threads.toolbar.all"),
  };
}

function primaryAction(info: GitRepoInfo | null): Operation {
  if (!info) return "both";
  if (!info.is_repo) return "init";
  if (info.local_only !== false) return "commit";
  if (info.dirty) return info.remotes.length && !info.behind && !info.detached ? "both" : "commit";
  if (info.behind && !info.ahead) return "pull";
  if (info.remotes.length && !info.unborn && (info.ahead || !info.upstream)) return "push";
  if (info.gh_available && info.github_repo && info.branch !== info.default_branch) return "pr";
  return info.remotes.length ? "both" : "commit";
}

export function ThreadGitActions(props: Props) {
  const { info, refresh, locked } = props;
  const t = useT();
  const labels = useLabels();
  const [menu, setMenu] = useState(false);
  const [review, setReview] = useState<Operation | null>(null);
  const primary = primaryAction(info);
  const Icon = icons[primary];
  const repo = info?.is_repo;
  const local = info?.local_only !== false;
  const pr = !local && info.github_repo && info.gh_available;
  const operations: Operation[] = repo ? ["commit", "both", "push", "pull"] : ["init"];
  if (repo && pr) operations.push(info.dirty ? "all" : "pr");

  useEffect(() => {
    window.addEventListener("focus", refresh);
    return () => window.removeEventListener("focus", refresh);
  }, [refresh]);
  const wasLocked = useRef(locked);
  useEffect(() => {
    if (wasLocked.current && !locked) refresh();
    wasLocked.current = locked;
  }, [locked, refresh]);

  function choose(action: Operation) {
    setMenu(false);
    refresh();
    setReview(action);
  }
  return <>
    <CaptionButton icon={<Icon className="size-3.5 text-muted-foreground" />} label={labels[primary]}
      disabled={locked || !info?.git_available} title={info && !info.git_available ? t("ide_git.not_installed") : labels[primary]}
      onClick={() => choose(primary)} menu={t("ide_git.git_options")} expanded={menu}
      setExpanded={(open) => { if (open) refresh(); setMenu(open); }}>
      {operations.map((action) => {
        const Glyph = icons[action];
        return <ThreadMenuItem key={action} icon={<Glyph className="size-3.5" />} label={labels[action]}
          disabled={locked || !info?.git_available || (local && action !== "commit" && action !== "init") || (action === "pull" && !info.upstream) ||
            (["push", "both", "pr", "all"].includes(action) && !info.remotes.length)}
          onSelect={() => choose(action)} />;
      })}
      {repo && local && <p className="px-2 py-1 text-xs text-muted-foreground">{t("ide_threads.toolbar.local_only")}</p>}
      <ThreadMenuSeparator />
      <ThreadMenuItem label={t("ide_git.refresh")} icon={<RefreshCw className="size-3.5" />} onSelect={() => { setMenu(false); refresh(); }} />
      <ThreadMenuItem label={t("ide_threads.header.show_in_git")} icon={<FolderGit2 className="size-3.5" />}
        onSelect={() => { setMenu(false); useIdeSidePanelStore.getState().openTab("git"); }} />
    </CaptionButton>
    {review && <GitReview {...props} action={review} close={() => setReview(null)} />}
  </>;
}

function GitReview({ folder, info, locked, refresh, action, close }: Props & { action: Operation; close: () => void }) {
  const t = useT();
  const labels = useLabels();
  const workspace = folderViewId(folder);
  const toast = useEventStore((s) => s.pushToast);
  const [status, setStatus] = useState<ScmStatus>();
  const [checked, setChecked] = useState<string[]>([]);
  const [message, setMessage] = useState("");
  const [branch, setBranch] = useState(info?.suggested_branch ?? "");
  const [confirm, setConfirm] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [newBranch, setNewBranch] = useState(false);
  const [draft, setDraft] = useState(false);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [finished, setFinished] = useState(false);
  const [url, setUrl] = useState("");

  useEffect(() => {
    if (action === "init") return;
    const controller = new AbortController();
    void scmApi.status(workspace, controller.signal).then((next) => {
      if (controller.signal.aborted) return;
      if (!next.available) { setError(next.reason); return; }
      setStatus(next);
      // Preserve partially staged files. Only stage more if the person checks them.
      setChecked(initialSelection(next));
    }).catch((e) => { if (!controller.signal.aborted) setError(e.message); });
    return () => controller.abort();
  }, [workspace, action]);

  const commit = ["commit", "both", "all"].includes(action);
  const pull = action === "pull";
  const request = action === "pr" || action === "all";
  const push = request || action === "push" || action === "both";
  const staged = status?.staged ?? [];
  const count = staged.length + checked.length;
  const target = newBranch ? branch.trim() : status?.branch;
  const remote = status?.push_remote;
  const local = status?.local_only !== false || info?.local_only !== false;
  const upstream = pull ? status?.upstream ?? "" : remote && target ? remote + "/" + target : "";
  const defaultBranch = target === info?.default_branch;
  const needsConfirmation = push && defaultBranch;
  const canBranch = Boolean(commit && status && !status.unborn && !busy && !finished && !locked);
  const blocked = status && (
    status.operation || status.merge.length || status.truncated ? t("ide_threads.toolbar.resolve") :
    !newBranch && status.detached ? t("ide_git.detached") :
    commit && !status.changes.length && !staged.length ? t("ide_git.no_changes") :
    (push || pull) && local ? t("ide_threads.toolbar.local_only") :
    push && !remote ? t("ide_git.no_remote") :
    push && !newBranch && status.behind ? t("ide_threads.toolbar.behind") :
    pull && (staged.length || status.changes.length || status.ahead) ? t("ide_threads.toolbar.resolve") :
    request && target === info?.default_branch ? t("ide_git.switch_feature_branch") : ""
  );

  async function execute() {
    setBusy(true);
    setError("");
    const results: string[] = [];
    try {
      if (action === "init") {
        await prepareGit(folder, { mode: "init", branch: "", base: "" });
        results.push(t("ide_git.initialized"));
      } else if (status) {
        const latest = await scmApi.status(workspace);
        if ((push || pull) && latest.local_only !== false) throw new Error(t("ide_threads.toolbar.local_only"));
        if (!latest.available || latest.truncated || latest.push_remote !== remote ||
          latest.branch !== status.branch || latest.head !== status.head || latest.behind !== status.behind || latest.ahead !== status.ahead ||
          latest.operation !== status.operation || latest.upstream !== status.upstream || latest.merge.length ||
          JSON.stringify([latest.remotes, latest.staged, latest.changes]) !== JSON.stringify([status.remotes, status.staged, status.changes])) {
          throw new Error(t("ide_threads.toolbar.changed"));
        }
        if (newBranch) await scmApi.createBranch(workspace, branch.trim());
        if (commit) {
          if (checked.length) await scmApi.stage(workspace, checked);
          let subject = message.trim();
          if (!subject) {
            setGenerating(true);
            const generated = await scmApi.generateCommitMessage(workspace);
            setGenerating(false);
            subject = generated.message.trim();
            if (!subject) throw new Error(t("ide_git.no_changes"));
            setMessage(subject);
            // Generation can take several seconds. Don't include files another tool staged meanwhile.
            const after = await scmApi.status(workspace);
            const expected = new Set([...checked, ...staged.map((file) => file.path)]);
            if (!after.available || after.truncated || after.merge.length || after.operation ||
              after.branch !== target || after.head !== status.head || after.staged.length !== expected.size ||
              after.staged.some((file) => !expected.has(file.path))) {
              throw new Error(t("ide_threads.toolbar.changed"));
            }
          }
          const { commit: sha } = await scmApi.commitChanges(workspace, subject);
          results.push(fill(t("ide_git.committed"), { sha }));
        }
        if (pull) {
          await scmApi.pull(workspace);
          results.push(t("ide_threads.toolbar.pulled"));
        }
        if (push && (commit || !status.upstream || status.ahead)) {
          const pushed = await scmApi.push(workspace, { remote, reviewed_branch: target });
          results.push(fill(t("ide_git.pushed_to"), { upstream: pushed.upstream }));
        }
        if (request) {
          const result = await openPullRequest(folder, { title, body, draft });
          setUrl(result.url);
          setFinished(true);
          return;
        }
      }
      toast("success", results.join(" "));
      close();
    } catch (e) {
      // Staging, creating a branch and committing can succeed before a later step fails.
      // Never replay those steps from a stale review.
      setConfirm(false);
      setError([...results, (e as Error).message].join(" "));
      setFinished(true);
    } finally {
      setGenerating(false);
      setBusy(false);
      refresh();
    }
  }

  const synced = action === "push" && status?.upstream && !status.ahead && !status.behind;
  const disabled = busy || finished || locked || Boolean(blocked) || synced || (action === "init" ? info?.is_repo !== false :
    !status || (commit && !count) || !target || (pull && !status.upstream));
  const switchBranch = () => { setConfirm(false); setNewBranch(true); };
  if (confirm && status) return <CaptionDialog title={t("ide_threads.toolbar.confirm_default")}
    folder={status.root} close={() => setConfirm(false)} busy={busy}>
    <p>{fill(t("ide_threads.toolbar.confirm_body"), { target: upstream || "", count: status.ahead })}</p>
    <div className="mt-5 flex flex-wrap justify-end gap-2">
      <button type="button" className={quiet + " mr-auto"} disabled={busy} onClick={() => setConfirm(false)}>{t("common.cancel")}</button>
      {canBranch && <button type="button" className={quiet + " border border-border"} onClick={switchBranch}>{t("ide_threads.toolbar.new_branch")}</button>}
      <button type="button" className={submit} disabled={disabled} onClick={() => void execute()}>
        {busy && <Loader2 className="mr-1 inline size-3.5 animate-spin" />}{generating ? t("ide_git.generating_pr_copy") : labels[action]}
      </button>
    </div>
  </CaptionDialog>;
  return <CaptionDialog title={commit ? t("ide_threads.toolbar.review") : labels[action]} folder={status?.root || folder}
    description={commit ? t("ide_threads.toolbar.review_hint") : undefined} close={close} busy={busy}>
    <div className="space-y-3">
      {action === "init" ? <p>{fill(t("ide_git.init_note"), { branch: "main" })}</p> : status ? <>
        <div className="space-y-3 rounded-xl bg-foreground/[.035] p-3 ring-1 ring-foreground/5">
          <div className="flex items-center gap-2">
            <span className="text-muted-foreground">{t("ide_git.branch")}</span>
            <span className="min-w-0 flex-1 truncate font-medium" title={target || status.head}>
              {target || status.branch || status.head.slice(0, 8)}
            </span>
            {defaultBranch && <span className="text-xs text-warning">{t("ide_threads.toolbar.default_branch")}</span>}
          </div>
          {newBranch && <div className="flex items-center gap-1">
            <input autoFocus className={field} placeholder={t("ide_git.branch_name")} aria-label={t("ide_git.branch_name")}
              value={branch} disabled={busy} onChange={(e) => setBranch(e.target.value)} />
            <button type="button" className={quiet} disabled={busy} onClick={() => setNewBranch(false)}>{t("common.back")}</button>
          </div>}
          {local ? <p className="text-xs text-muted-foreground">{t("ide_threads.toolbar.local_only")}</p>
            : (push || pull) && upstream && <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <GitBranch className="size-3.5 shrink-0" />
              <span className="truncate" title={upstream}>{labels[action]} {pull ? "←" : "→"} {upstream}</span>
            </div>}
          {commit && staged.length + status.changes.length > 0 &&
            <CommitFiles status={status} checked={checked} onChange={setChecked} busy={busy || finished} />}
        </div>
        {commit && staged.length + status.changes.length > 0 && <label className="block space-y-1.5">
          <span className="font-medium">{t("ide_threads.toolbar.message")}</span>
          <textarea className={field + " resize-y"} value={message} rows={2} disabled={busy || finished} onChange={(e) => setMessage(e.target.value)}
            placeholder={t("ide_threads.toolbar.auto")} aria-label={t("ide_git.commit_message")} />
        </label>}
        {request && <>
          <input className={field} disabled={busy} value={title} onChange={(e) => setTitle(e.target.value)} placeholder={t("ide_git.pr_title_placeholder")} aria-label={t("ide_git.pr_title")} />
          <textarea className={field} disabled={busy} value={body} onChange={(e) => setBody(e.target.value)} placeholder={t("ide_git.pr_body_placeholder")} aria-label={t("ide_git.pr_body")} />
          <label className="flex items-center gap-2"><input type="checkbox" disabled={busy} checked={draft} onChange={(e) => setDraft(e.target.checked)} />{t("ide_git.drafts")}</label>
        </>}
        {synced && <p>{fill(t("ide_side_panel.git.scm.synced_tip"), { upstream })}</p>}
      </> : !error && <p>{t("ide_git.reading_repo")}</p>}
      {url && <button className="break-all text-primary underline" onClick={() => openSafeHttpUrl(url)}>{url}</button>}
      {(blocked || error) && <p role="alert" className="whitespace-pre-wrap break-words text-xs text-destructive">{error || blocked}</p>}
      <div className="flex flex-wrap justify-end gap-2">
        {canBranch && !newBranch && <button type="button" disabled={!count} className={quiet + " order-2 border border-border text-foreground disabled:opacity-50"}
          onClick={switchBranch}>{t("ide_threads.toolbar.new_branch")}</button>}
        <button type="button" className={quiet} disabled={busy} onClick={close}>{t(finished ? "common.close" : "common.cancel")}</button>
        {!finished && <button type="button" className={submit + " order-3"} disabled={disabled}
          onClick={() => needsConfirmation ? setConfirm(true) : void execute()}>
          {busy && <Loader2 className="mr-1 inline size-3.5 animate-spin" />}{generating ? t("ide_git.generating_pr_copy") : labels[action]}
        </button>}
      </div>
    </div>
  </CaptionDialog>;
}
