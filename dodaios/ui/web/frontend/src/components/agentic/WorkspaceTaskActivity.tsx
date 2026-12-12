import { useState } from "react";
import { Activity, X } from "lucide-react";
import { useT } from "@/i18n";
import { refreshStatusLight, useStatusLightStore, type StatusRow } from "@/components/layout/statusLightStore";

type TaskRow = StatusRow & {
  events?: { id?: string; message?: string }[];
  error?: string;
  artifact_links?: { label: string; href: string }[];
};

/** Only app routes may be opened from a task record. Never turn a file path into a link. */
function safeArtifactHref(href: string): string | null {
  let decoded: string;
  try { decoded = decodeURIComponent(href); } catch { return null; }
  const outputFile = /^\/api\/outputs\/[^/]+\/files\/tasks\/[^/]+\/artifacts\/files\/.+\/download$/;
  const orderArtifact = /^\/api\/agent-chat\/factory\/orders\/[^/]+\/artifacts\/[^/]+$/;
  if ((!outputFile.test(decoded) && !orderArtifact.test(decoded)) || decoded.includes("\\")
    || /[?#]/.test(href) || decoded.includes("%") || decoded.split("/").some((part) => part === "." || part === "..")) return null;
  return href;
}

const KNOWN_STATES = new Set(["queued", "running", "blocked", "failed", "interrupted", "cancelled", "done", "completed"]);

export function WorkspaceTaskActivity() {
  const t = useT();
  const light = useStatusLightStore((state) => state.light);
  const stale = useStatusLightStore((state) => state.error);
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const history = light?.jobs as TaskRow[] | undefined;
  const live = (light?.running ?? []).filter((row): row is TaskRow => row.kind === "job");
  const jobs = history ? [...history, ...live.filter((row) => !history.some(
    (item) => (item.job_id || item.id) === (row.job_id || row.id),
  ))] : live;
  const byId = new Map(jobs.map((job) => [job.job_id || job.id, job]));

  return <div className="absolute right-3 top-3 z-40" data-testid="workspace-task-activity">
    <button type="button" aria-label={t("task_activity.title")} aria-expanded={open}
      onClick={() => { setOpen((value) => !value); void refreshStatusLight(); }}
      className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-xs font-medium shadow-sm hover:bg-accent">
      <Activity className="h-4 w-4" />{t("task_activity.title")}
    </button>
    {open && <section aria-label={t("task_activity.title")}
      className="mt-2 flex max-h-[min(70vh,620px)] w-[min(400px,calc(100vw-32px))] flex-col overflow-hidden rounded-xl border border-border bg-card shadow-xl">
      <div className="flex items-center justify-between border-b border-border px-4 py-3">
        <h2 className="text-sm font-semibold">{t("task_activity.title")}</h2>
        <button type="button" aria-label={t("common.close")} onClick={() => setOpen(false)} className="rounded p-1 hover:bg-accent"><X className="h-4 w-4" /></button>
      </div>
      <div className="overflow-y-auto p-3 text-sm">
        {stale && <p role="status" className="mb-2 rounded bg-amber-500/10 px-2 py-1 text-xs text-amber-700 dark:text-amber-300">{t("task_activity.stale")}</p>}
        {!history && <p className="mb-2 text-xs text-muted-foreground">{t("task_activity.history_unavailable")}</p>}
        {jobs.length === 0 && <p className="py-4 text-center text-muted-foreground">{t("task_activity.empty")}</p>}
        <ol className="space-y-2">
          {jobs.map((job) => {
            const id = job.job_id || job.id;
            const state = KNOWN_STATES.has(job.state) ? job.state : "unknown";
            return <li key={id} data-testid={`task-${id}`} data-selected={selected === id ? "true" : undefined}
              className="rounded-lg border border-border p-3">
              <button type="button" onClick={() => setSelected(selected === id ? null : id)}
                className="flex w-full items-start justify-between gap-2 text-left font-medium">
                <span className="min-w-0 break-words">{job.title || id}</span>
                <span className="shrink-0 rounded bg-muted px-1.5 py-0.5 text-xs font-normal">{t(`task_activity.state.${state}`)}</span>
              </button>
              {job.runner && <p className="mt-1 text-xs text-muted-foreground">{t("task_activity.agent")}: {job.runner}</p>}
              {job.progress && <p className="mt-1 break-words text-xs">{job.progress}</p>}
              {(job.dependencies?.length ?? 0) > 0 && <div className="mt-2 text-xs">
                <span className="text-muted-foreground">{t("task_activity.depends_on")}: </span>
                {job.dependencies?.map((dependency, index) => <span key={dependency}>
                  {index > 0 ? ", " : ""}
                  {byId.has(dependency)
                    ? <button type="button" className="underline hover:text-primary" onClick={() => setSelected(dependency)}>{byId.get(dependency)?.title || dependency}</button>
                    : <span title={t("task_activity.dependency_unavailable")}>{dependency}</span>}
                  {job.dependency_states?.[dependency] && <span className="text-muted-foreground"> ({t(`task_activity.state.${KNOWN_STATES.has(job.dependency_states[dependency]) ? job.dependency_states[dependency] : "unknown"}`)})</span>}
                </span>)}
              </div>}
              {selected === id && <div className="mt-3 space-y-2 border-t border-border pt-2 text-xs">
                {job.summary && <p className="break-words">{job.summary}</p>}
                {job.error && <p className="break-words text-destructive">{job.error}</p>}
                <div><h3 className="font-medium">{t("task_activity.log")}</h3>
                  {job.events?.length ? <ol className="mt-1 space-y-1">{job.events.map((event, index) =>
                    <li key={event.id || index} className="break-words text-muted-foreground">{event.message}</li>)}</ol>
                    : <p className="text-muted-foreground">{t("task_activity.log_unavailable")}</p>}
                </div>
                <div><h3 className="font-medium">{t("task_activity.artifacts")}</h3>
                  {job.artifact_links?.some((item) => safeArtifactHref(item.href))
                    ? <ul>{job.artifact_links.filter((item) => safeArtifactHref(item.href)).map((item) =>
                      <li key={item.href}><a href={safeArtifactHref(item.href)!} className="underline" target="_blank" rel="noopener noreferrer">{item.label}</a></li>)}</ul>
                    : <p className="text-muted-foreground">{t("task_activity.no_artifacts")}</p>}
                </div>
              </div>}
            </li>;
          })}
        </ol>
      </div>
    </section>}
  </div>;
}
