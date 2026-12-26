const RUN_ON_KEY = "jarvis.agenticIde.runOn.";

/** The picker's value for "let automatic placement choose" (Settings, Computers). */
export const RUN_ON_AUTO = "auto";

/** The computer last chosen for a project's new workspaces; storage may be blocked. */
export function storedRunOn(projectId: string | undefined): string | null {
  if (!projectId) return null;
  try {
    return localStorage.getItem(RUN_ON_KEY + projectId) || null;
  } catch {
    return null;
  }
}

export function storeRunOn(projectId: string | undefined, computerId: string | null): void {
  if (!projectId) return;
  try {
    if (computerId) localStorage.setItem(RUN_ON_KEY + projectId, computerId);
    else localStorage.removeItem(RUN_ON_KEY + projectId);
  } catch {
    /* a convenience only */
  }
}
