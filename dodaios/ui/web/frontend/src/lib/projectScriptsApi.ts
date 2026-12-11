/** Client for repository project & worktree scripts (`dodaios.json` / `t3.json`). */

export interface ProjectScriptAction {
  id: string;
  label: string;
  command: string;
  run_on_worktree_create: boolean;
}

export interface ProjectScriptsConfig {
  source: string | null;
  path: string | null;
  setup: string[];
  actions: ProjectScriptAction[];
  copy_files: string[];
  ignore: string[];
  error: string | null;
}

export interface ProjectScriptRunResult {
  ok: boolean;
  command: string;
  returncode: number;
  stdout: string;
  stderr: string;
  duration_ms: number;
  timed_out: boolean;
}

const _cache = new Map<string, ProjectScriptsConfig>();

export function cachedProjectScripts(folder: string): ProjectScriptsConfig | undefined {
  return _cache.get(folder);
}

export async function loadProjectScripts(folder: string): Promise<ProjectScriptsConfig | null> {
  if (!folder) return null;
  try {
    const res = await fetch(
      `/api/agentic-ide/git/project-scripts?folder=${encodeURIComponent(folder)}`,
    );
    if (!res.ok) return null;
    const data = (await res.json()) as ProjectScriptsConfig;
    _cache.set(folder, data);
    return data;
  } catch {
    return null;
  }
}

export async function runProjectScriptAction(
  folder: string,
  actionId: string,
): Promise<ProjectScriptRunResult> {
  const res = await fetch("/api/agentic-ide/git/project-scripts/run", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ folder, action_id: actionId }),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(body.detail ?? `HTTP ${res.status}`);
  }
  return body as ProjectScriptRunResult;
}
