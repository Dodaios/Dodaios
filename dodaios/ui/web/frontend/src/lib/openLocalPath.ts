/**
 * Open or reveal a file or folder on this computer, and query available
 * desktop editors for right-click file menus.
 *
 * The desktop app is a web view. Sending the path to `window.open` or letting
 * a link navigate would load it inside that window and reload the app. This
 * asks the backend to hand the path to the operating system instead.
 */

export interface FileEditorLauncher {
  id: string;
  label: string;
  installed?: boolean;
}

export interface FileLaunchers {
  file_manager: boolean;
  editors: FileEditorLauncher[];
}

export interface ResolvedLocalPath {
  path: string;
  can_open_default: boolean;
  is_dir: boolean;
}

export const NO_FILE_LAUNCHERS: FileLaunchers = {
  file_manager: false,
  editors: [],
};

let fileLauncherCache: FileLaunchers | null = null;
let fileLauncherRequest: Promise<FileLaunchers> | null = null;

/** Cached desktop file launchers, or null if not fetched yet. */
export function cachedFileLaunchers(): FileLaunchers | null {
  return fileLauncherCache;
}

/** Load desktop file launchers once and cache successful answers for the session. */
export function loadFileLaunchers(): Promise<FileLaunchers> {
  if (fileLauncherCache) return Promise.resolve(fileLauncherCache);
  if (fileLauncherRequest) return fileLauncherRequest;
  fileLauncherRequest = fetch("/api/settings/file-launchers")
    .then(async (res) => {
      if (!res.ok) return null;
      const data = (await res.json().catch(() => null)) as Partial<FileLaunchers> | null;
      if (!data) return null;
      const found: FileLaunchers = {
        file_manager: Boolean(data.file_manager),
        editors: Array.isArray(data.editors) ? data.editors : [],
      };
      fileLauncherCache = found;
      return found;
    })
    .catch(() => null)
    .then((found) => found ?? NO_FILE_LAUNCHERS)
    .finally(() => {
      fileLauncherRequest = null;
    });
  return fileLauncherRequest;
}

/** Test hook: clear cached file launchers between tests. */
export function resetFileLaunchersForTests(): void {
  fileLauncherCache = null;
  fileLauncherRequest = null;
}

/** Join a relative file path to its enclosing working directory for display/copy. */
export function resolveFileDisplayPath(path: string, cwd?: string): string {
  const clean = path.trim();
  if (/^(?:[a-z]:[\\/]|[\\/]|~(?:[\\/]|$))/i.test(clean) || !cwd) return clean;
  const separator = cwd.includes("\\") && !cwd.includes("/") ? "\\" : "/";
  const relative = clean.replace(/^\.[\\/]/, "").split(/[\\/]/).join(separator);
  return `${cwd.replace(/[\\/]+$/, "")}${separator}${relative}`;
}

export async function resolveLocalPath(
  path: string,
  options?: { cwd?: string; folders?: string[] },
): Promise<ResolvedLocalPath | null> {
  if (!path) return null;
  try {
    const payload: Record<string, unknown> = { path };
    if (options?.cwd) payload.cwd = options.cwd;
    if (options?.folders?.length) payload.folders = options.folders;
    const res = await fetch("/api/settings/resolve-path", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) return null;
    const data = (await res.json().catch(() => null)) as Partial<ResolvedLocalPath> | null;
    if (!data || typeof data.path !== "string" || !data.path) return null;
    return {
      path: data.path,
      can_open_default: data.can_open_default !== false,
      is_dir: Boolean(data.is_dir),
    };
  } catch {
    return null;
  }
}

export async function openLocalPath(
  path: string,
  options?: { cwd?: string; folders?: string[]; opener?: string },
): Promise<boolean> {
  if (!path) return false;
  try {
    const payload: Record<string, unknown> = { path };
    if (options?.cwd) payload.cwd = options.cwd;
    if (options?.folders?.length) payload.folders = options.folders;
    if (options?.opener) payload.opener = options.opener;
    const res = await fetch("/api/settings/open-path", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) return false;
    const data = (await res.json().catch(() => null)) as { opened?: boolean } | null;
    return data?.opened === true;
  } catch {
    // The bridge can be absent. A failed open must not navigate this window.
    return false;
  }
}
