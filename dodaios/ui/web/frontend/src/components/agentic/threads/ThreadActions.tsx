import { BrandedSelect } from "@/components/ui/select";
import { useEffect, useState } from "react";
import { Check, Copy, FolderOpen, Pencil, Play, Plus, SquareTerminal, Trash2 } from "lucide-react";
import { fill, useT } from "@/i18n";
import { robustCopy } from "@/lib/clipboard";
import type { GitRepoInfo } from "@/lib/gitApi";
import { cachedFileLaunchers, loadFileLaunchers, openLocalPath } from "@/lib/openLocalPath";
import { loadProjectScripts, type ProjectScriptsConfig } from "@/lib/projectScriptsApi";
import { useEventStore } from "@/store/events";
import { useThreadTerminalsStore } from "@/store/threadTerminals";
import { FILE_MANAGER_LABEL } from "../projectLaunchers";
import { CaptionButton, CaptionDialog, field, quiet, submit } from "./CaptionButton";
import { EditorLogo } from "./ProjectMenu";
import { ThreadMenuHeading, ThreadMenuItem, ThreadMenuSeparator } from "./ThreadPopover";
import { ThreadGitActions } from "./ThreadGitActions";

interface Action { label: string; command: string }

function readActions(key: string): Action[] {
  try {
    const data: unknown = JSON.parse(localStorage.getItem(key) || "[]");
    return Array.isArray(data) ? data.filter((a) => typeof a?.label === "string" && typeof a.command === "string") : [];
  } catch {
    return []; // The browser may block storage or hold an older format.
  }
}

function ProjectActions({ folder, projectPath }: { folder: string; projectPath: string }) {
  const t = useT();
  const toast = useEventStore((s) => s.pushToast);
  const key = "dodaios.projectActions.v1:" + projectPath;
  const [actions, setActions] = useState(() => readActions(key));
  const [scripts, setScripts] = useState<ProjectScriptsConfig | null>(null);
  const [menu, setMenu] = useState(false);
  const [draft, setDraft] = useState<(Action & { index: number }) | null>(null);
  const current = actions[0];
  const add = t("ide_threads.toolbar.add");
  const available = scripts?.actions.filter((entry) => !actions.some((a) => a.command === entry.command)) ?? [];

  // A checkout can acquire a script file while this thread stays open.
  const adding = draft?.index === -1;
  useEffect(() => {
    let live = true;
    const reload = () => {
      void loadProjectScripts(folder).then((value) => { if (live) setScripts(value); });
    };
    reload();
    window.addEventListener("focus", reload);
    return () => { live = false; window.removeEventListener("focus", reload); };
  }, [folder, menu, adding]);

  function save(next: Action[]) {
    try {
      localStorage.setItem(key, JSON.stringify(next));
      setActions(next);
      setDraft(null);
    } catch {
      toast("error", t("common.save_failed"));
    }
  }

  function run(action: Action) {
    setMenu(false);
    const terminals = useThreadTerminalsStore.getState();
    if (terminals.folder !== folder || !terminals.addShell(action)) {
      toast("error", t("ide_threads.toolbar.no_terminal"));
    }
  }

  function edit(index = -1, action = actions[index]) {
    setMenu(false);
    setDraft({ index, label: action?.label ?? "", command: action?.command ?? "" });
  }

  const valid = draft && draft.label.trim() && draft.command.trim() && !/[\x00-\x1f\x7f]/.test(draft.command);
  return <>
    <CaptionButton icon={current ? <Play className="size-3.5" /> : <Plus className="size-3.5" />}
      label={current?.label || add} title={current?.command} onClick={() => current ? run(current) : edit()}
      menu={t("ide_projects.project_actions")} expanded={menu} setExpanded={setMenu}>
      {(actions.length > 0 || available.length > 0) && <>
        {actions.map((action, index) => <div key={index} className="flex items-center" title={action.command}>
          <div className="min-w-0 flex-1"><ThreadMenuItem icon={<Play className="size-3.5" />} label={action.label} onSelect={() => run(action)} /></div>
          <button type="button" className="rounded-md p-2 text-muted-foreground hover:bg-secondary hover:text-foreground"
            aria-label={fill(t("ide_threads.toolbar.edit"), { action: action.label })} onClick={() => edit(index)}>
            <Pencil className="size-3.5" />
          </button>
        </div>)}
        {available.length > 0 && <ThreadMenuHeading>{scripts?.source}</ThreadMenuHeading>}
        {available.map((action) => <ThreadMenuItem key={action.id} icon={<Plus className="size-3.5" />}
          label={action.label} hint={t("ide_threads.toolbar.import")} onSelect={() => edit(-1, action)} />)}
        <ThreadMenuSeparator />
        <ThreadMenuItem label={add} icon={<Plus className="size-3.5" />} onSelect={() => edit()} />
      </>}
    </CaptionButton>
    {draft && <CaptionDialog title={draft.index < 0 ? add : fill(t("ide_threads.toolbar.edit"), { action: actions[draft.index].label })}
      folder={folder} close={() => setDraft(null)}>
      <form className="space-y-4" onSubmit={(event) => {
        event.preventDefault();
        if (!valid) return;
        const next = [...actions];
        next[draft.index < 0 ? next.length : draft.index] = { label: draft.label.trim(), command: draft.command.trim() };
        save(next);
      }}>
        {adding && available.length > 0 && <label className="block space-y-1.5">
          <span>{scripts?.source}</span>
          <BrandedSelect className={field} value="" ariaLabel={t("ide_threads.toolbar.import")}
            placeholder={t("ide_threads.toolbar.import")}
            options={available.map(entry => ({ value: entry.id, label: entry.label }))}
            onValueChange={value => {
              const entry = available.find(item => item.id === value);
              if (entry) edit(-1, entry);
            }} />
        </label>}
        <label className="block space-y-1.5"><span>{t("ide_threads.toolbar.name")}</span>
          <input autoFocus className={field} maxLength={60} value={draft.label} onChange={(e) => setDraft({ ...draft, label: e.target.value })} />
        </label>
        <label className="block space-y-1.5"><span>{t("ide_threads.toolbar.command")}</span>
          <textarea className={field + " font-mono"} rows={2} spellCheck={false} value={draft.command}
            onChange={(e) => setDraft({ ...draft, command: e.target.value })} />
        </label>
        <p className="text-xs text-muted-foreground">{t("ide_threads.toolbar.local")}</p>
        <div className="flex justify-end gap-2">
          {draft.index >= 0 && <button type="button" className="mr-auto flex items-center gap-1 text-destructive"
            onClick={() => save(actions.filter((_, i) => i !== draft.index))}><Trash2 className="size-3.5" />{t("common.delete")}</button>}
          <button type="button" className={quiet} onClick={() => setDraft(null)}>{t("common.cancel")}</button>
          <button type="submit" className={submit} disabled={!valid}>{t("common.save")}</button>
        </div>
      </form>
    </CaptionDialog>}
  </>;
}

const OPENER = "dodaios.threadOpener.v1";

function OpenProject({ folder }: { folder: string }) {
  const t = useT();
  const toast = useEventStore((s) => s.pushToast);
  const [menu, setMenu] = useState(false);
  const [launchers, setLaunchers] = useState(cachedFileLaunchers);
  const [preference, setPreference] = useState(() => {
    try { return localStorage.getItem(OPENER); } catch { return null; } // Session only.
  });
  useEffect(() => { void loadFileLaunchers().then(setLaunchers); }, []);
  const editors = launchers?.editors ?? [];
  const installed = editors.filter((e) => e.installed !== false);
  const editor = installed.find((e) => e.id === preference) ?? (preference === "default" && launchers?.file_manager ? undefined : installed[0]);
  const manager = t(FILE_MANAGER_LABEL);
  const primary = editor?.id ?? (launchers?.file_manager ? "default" : "");
  const icon = (id: string, dim = false) => id === "default" ? <FolderOpen className="size-3.5" /> : <EditorLogo id={id} dim={dim} />;
  const tick = <Check className="size-3.5" />;
  async function open(id: string, label: string) {
    setMenu(false);
    if (!await openLocalPath(folder, { opener: id })) {
      toast("error", fill(t("ide_projects.open_failed"), { label }));
      return;
    }
    setPreference(id);
    try { localStorage.setItem(OPENER, id); } catch { /* The preference still works in this view. */ }
  }
  return <CaptionButton icon={primary ? icon(primary) : <FolderOpen className="size-3.5" />} label={t("ide_git.open")}
    title={editor ? fill(t("ide_projects.open_in"), { editor: editor.label }) : primary ? manager : t("ide_threads.toolbar.open")}
    onClick={() => primary ? void open(primary, editor?.label ?? manager) : setMenu(true)}
    menu={t("ide_threads.toolbar.open")} expanded={menu} setExpanded={setMenu}>
    {editors.map((entry) => <ThreadMenuItem key={entry.id} icon={icon(entry.id, entry.installed === false)}
      label={entry.label} disabled={entry.installed === false} onSelect={() => void open(entry.id, entry.label)}
      hint={entry.installed === false ? t("ide_projects.not_installed") : primary === entry.id ? tick : undefined} />)}
    {launchers?.file_manager && <ThreadMenuItem icon={icon("default")} label={manager}
      hint={primary === "default" ? tick : undefined} onSelect={() => void open("default", manager)} />}
    {primary && <ThreadMenuSeparator />}
    <ThreadMenuItem icon={<SquareTerminal className="size-3.5" />} label={t("ide_threads.new_terminal")} onSelect={() => {
      setMenu(false);
      if (!useThreadTerminalsStore.getState().addShell()) toast("error", t("ide_threads.toolbar.no_terminal"));
    }} />
    <ThreadMenuItem icon={<Copy className="size-3.5" />} label={t("ide_projects.copy_path")} onSelect={async () => {
      setMenu(false);
      if (!await robustCopy(folder)) toast("error", t("ide_projects.path_copy_failed"));
    }} />
  </CaptionButton>;
}

export function ThreadActions({ projectPath, ...git }: {
  folder: string; projectPath: string; info: GitRepoInfo | null; refresh: () => void; locked: boolean;
}) {
  return <div data-testid="thread-actions" className="mr-1 flex items-center gap-1 min-[960px]:gap-3"
    onKeyDown={(event) => event.stopPropagation()} onClick={(event) => event.stopPropagation()}>
    <ProjectActions key={projectPath} folder={git.folder} projectPath={projectPath} />
    <OpenProject folder={git.folder} />
    <ThreadGitActions {...git} />
  </div>;
}
