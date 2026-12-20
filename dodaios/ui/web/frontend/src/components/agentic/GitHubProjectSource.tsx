import { useEffect, useMemo, useRef, useState } from "react";
import { BookMarked, Check, GitFork, Loader2, Lock, RefreshCw, Search } from "lucide-react";
import { useT } from "@/i18n";
import { GITHUB_REPO, gitHubRepoFromAddress, matchRepos } from "./folderPaths";
import { fetchGitHubRepos, type GitHubRepoList } from "./sidePanel/git/gitOverviewApi";

const BATCH = 50;

interface Props {
  value: string;
  busy: boolean;
  onChange: (value: string) => void;
  onBack: () => void;
}

export function GitHubProjectSource({ value, busy, onChange, onBack }: Props) {
  const t = useT();
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const [data, setData] = useState<GitHubRepoList | null>(null);
  const [failed, setFailed] = useState(false);
  const [revision, setRevision] = useState(0);
  const [active, setActive] = useState(-1);
  const [limit, setLimit] = useState(BATCH);
  const query = value.trim();
  const matches = useMemo(() => matchRepos(data?.repos ?? [], query), [data, query]);
  const loading = !data && !failed;

  useEffect(() => {
    let current = true;
    fetchGitHubRepos(revision > 0, true)
      .then((result) => { if (current) setData(result); })
      .catch(() => { if (current) setFailed(true); });
    return () => { current = false; };
  }, [revision]);

  useEffect(() => {
    if (active >= 0) list.current?.children[active]?.scrollIntoView({ block: "nearest" });
  }, [active]);

  const change = (next: string) => {
    setActive(-1);
    setLimit(BATCH);
    if (list.current) list.current.scrollTop = 0;
    onChange(gitHubRepoFromAddress(next) ?? next);
  };

  const status = loading ? t("ide_side_panel.git.pick_loading")
    : failed || data?.reason ? t("ide_project_sources.github_failed")
    : !data?.connected ? t("ide_folder_picker.github_not_connected")
    : !data.repos.length ? t("ide_folder_picker.github_empty")
    : !matches.length ? t("ide_side_panel.git.pick_empty") : "";

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2 rounded-lg border border-input bg-background px-3 focus-within:border-ring">
        <Search className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
        <input
          id="project-source"
          ref={input}
          value={value}
          readOnly={busy}
          autoComplete="off"
          spellCheck={false}
          placeholder={t("ide_side_panel.git.pick_search")}
          className="min-w-0 flex-1 bg-transparent py-2 text-sm outline-none"
          aria-controls="github-projects"
          aria-activedescendant={active >= 0 ? `github-project-${active}` : undefined}
          onChange={(event) => change(event.target.value)}
          onKeyDown={(event) => {
            if (busy || event.nativeEvent.isComposing) return;
            if (event.key === "Backspace" && !value) onBack();
            if ((event.key === "ArrowDown" || event.key === "ArrowUp") && matches.length) {
              event.preventDefault();
              const next = event.key === "ArrowDown" ? Math.min(active + 1, matches.length - 1)
                : Math.max(0, active - 1);
              setActive(next);
              if (next >= limit) setLimit(limit + BATCH);
            }
            if (event.key === "Enter" && (active >= 0 || (query && !GITHUB_REPO.test(query)))) {
              event.preventDefault();
              const row = matches[Math.max(0, active)];
              if (row) change(row.name);
            }
          }}
        />
        {data?.login && (
          <span className="max-w-[40%] truncate text-xs text-muted-foreground">
            <span className="hidden sm:inline">@{data.login} · </span>
            {query ? `${matches.length}/` : ""}{data.repos.length}
          </span>
        )}
        <button
          type="button"
          className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
          aria-label={t("ide_side_panel.git.scm.refresh")}
          disabled={loading || busy}
          onClick={() => {
            setFailed(false);
            setData(null);
            setActive(-1);
            setRevision(revision + 1);
            input.current?.focus();
          }}
        >
          {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
        </button>
      </div>
      {status && <p role="status" className="px-1 py-2 text-xs text-muted-foreground">{status}</p>}
      <div ref={list} id="github-projects" role="listbox" aria-label={t("ide_threads.cloud_repo_search")}
        className="max-h-[min(19rem,42dvh)] overflow-y-auto overscroll-contain empty:hidden">
        {matches.slice(0, limit).map((repo, index) => {
          const selected = repo.name.toLowerCase() === query.toLowerCase();
          return (
            <button type="button" role="option" key={repo.name} id={`github-project-${index}`}
              aria-selected={selected} disabled={busy} data-active={index === active}
              className="flex w-full items-center gap-2 rounded-lg px-2 py-2 text-left text-sm hover:bg-muted aria-selected:bg-muted data-[active=true]:bg-foreground/10"
              onClick={() => { change(repo.name); input.current?.focus(); }}>
              {repo.private ? <Lock className="h-4 w-4 shrink-0 text-muted-foreground" aria-label={t("ide_folder_picker.private_repo")} />
                : repo.fork ? <GitFork className="h-4 w-4 shrink-0 text-muted-foreground" />
                : <BookMarked className="h-4 w-4 shrink-0 text-muted-foreground" />}
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium" title={repo.name}>{repo.name}</span>
                {repo.description && <span className="block truncate text-xs text-muted-foreground">{repo.description}</span>}
              </span>
              {selected && <Check className="h-4 w-4 shrink-0" />}
            </button>
          );
        })}
      </div>
      {matches.length > limit && (
        <button type="button" disabled={busy} onClick={() => setLimit(limit + BATCH)}
          className="w-full rounded-md py-1 text-xs text-muted-foreground hover:bg-muted">
          {t("common.see_more")} ({limit}/{matches.length})
        </button>
      )}
    </div>
  );
}
