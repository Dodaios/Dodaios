import type { AgentChatProvider, AgentChatSession, AgentChatSurface, CreateSessionInput } from "@/lib/agentChatApi";
import { onLadder } from "@/lib/effortLadder";

export interface ComposerDraft {
  provider: string;
  accountId?: string;
  model: string;
  effort: string;
  /** The coding CLI's speed tier (fast mode); empty or absent = standard. */
  speed?: string;
  permissionMode: string;
  /** The permission mode to go back to when Plan is switched off. */
  buildMode: string;
  cwd: string;
  /** The connected computer a new thread runs on; empty or absent = this computer. */
  computerId?: string;
  /** GitHub repository slug (owner/repo) selected for provider cloud execution. */
  cloudRepo?: string;
  /** Remote branch name selected for provider cloud execution. */
  cloudBranch?: string;
}

/**
 * Where the composer's draft survives a reload. The front page keeps the key
 * it has always had, so picks made before the surface split still load; an
 * IDE store gets its own so the two never overwrite each other's picks.
 */
export function draftKey(surface: AgentChatSurface): string {
  // v2 for the front page (2026-08-25): the v1 draft was written while the
  // IDE's chat and the front page shared one store, so it carried the IDE's
  // last folder and a vendor permission mode the Jarvis ladder does not know.
  // A new key starts the Jarvis chat clean — the active brain, the home
  // folder, the ladder's default — instead of on a coding session's picks.
  return surface === "jarvis" ? "jarvis.agentChat.draft.v2" : `jarvis.agentChat.draft.${surface}.v1`;
}

export function readDraft(key: string): ComposerDraft {
  const empty: ComposerDraft = {
    provider: "",
    model: "",
    effort: "",
    permissionMode: "",
    buildMode: "",
    cwd: "",
  };
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return empty;
    const parsed = JSON.parse(raw) as Partial<ComposerDraft>;
    return { ...empty, ...parsed, speed: "" };
  } catch {
    return empty;
  }
}

export function writeDraft(key: string, draft: ComposerDraft): void {
  try {
    window.localStorage.setItem(key, JSON.stringify({ ...draft, speed: undefined }));
  } catch {
    /* storage blocked — the draft just does not survive a reload */
  }
}

/** A session patch the composer's draft must mirror. */
export function draftFromSession(session: AgentChatSession): ComposerDraft {
  const plan = session.permission_mode === "plan";
  return {
    provider: session.provider,
    accountId: session.account_id ?? "",
    model: session.model,
    effort: session.effort,
    speed: session.speed ?? "",
    permissionMode: session.permission_mode,
    // In Plan the session itself says where Build returns to. One that kept
    // none (a fork, a thread from a grid pane) shows the ladder's ask rung
    // (`planReturnMode`), never another thread's mode.
    buildMode: plan ? session.build_mode || "" : session.permission_mode,
    cwd: session.cwd,
    computerId: session.computer_id ?? "",
    cloudRepo: session.cloud_repo ?? "",
    cloudBranch: session.cloud_branch ?? "",
  };
}

/** The provider fields the permission fold reads — a catalog row or a joined option. */
export interface PermissionLadderSource {
  permission_modes?: readonly { id: string }[];
  default_permission_mode?: string;
}

/**
 * A permission pick the provider's ladder does not offer — a vendor word
 * carried over from another runner (a handover, a restored session, an old
 * draft) — snaps to the row's default, the same fold the catalog settle
 * applies, so the picker never shows a stance the runner cannot take (a
 * Devin thread must never wear another CLI's "full-access"). Plan is the
 * composer's own switch and passes through untouched.
 */
export function foldPermissionMode(mode: string, provider: PermissionLadderSource | null | undefined): string {
  if (mode === "plan") return mode;
  const ids = (provider?.permission_modes ?? []).map((entry) => entry.id);
  return onLadder(mode, ids, provider?.default_permission_mode ?? "");
}

/** The mode Build returns to: a foreign pick drops to none rather than riding onto the new runner. */
export function foldBuildMode(mode: string, provider: PermissionLadderSource | null | undefined): string {
  if (!mode || mode === "plan") return mode;
  const ids = (provider?.permission_modes ?? []).map((entry) => entry.id).filter((id) => id !== "plan");
  return onLadder(mode, ids, "");
}

/** A seat read back into the draft keeps only the permission picks its provider's ladder offers. */
export function foldDraftPermissions<T extends Pick<ComposerDraft, "permissionMode" | "buildMode">>(
  draft: T, provider: PermissionLadderSource | null | undefined,
): T {
  return {
    ...draft,
    permissionMode: foldPermissionMode(draft.permissionMode, provider),
    buildMode: foldBuildMode(draft.buildMode, provider),
  };
}

export function cloudFieldsForCreate(d: ComposerDraft): { computer_id?: string; cloud_repo?: string; cloud_branch?: string } {
  return {
    ...(d.computerId ? { computer_id: d.computerId } : {}),
    ...(d.cloudRepo ? { cloud_repo: d.cloudRepo } : {}),
    ...(d.cloudBranch ? { cloud_branch: d.cloudBranch } : {}),
  };
}

export function clearUnsupportedCloud(draft: ComposerDraft, hasCloud: boolean): Partial<ComposerDraft> {
  const wasCloud = Boolean(draft.computerId && (draft.computerId === "cloud" || draft.computerId.startsWith("cloud:")));
  return wasCloud && !hasCloud ? { computerId: "" } : {};
}

export function resetSpeedOnChange(draft: ComposerDraft, patch: Partial<ComposerDraft>) {
  const changed = (["model", "accountId", "computerId", "provider"] as const)
    .some((key) => patch[key] !== undefined && patch[key] !== draft[key]);
  return changed ? { ...patch, speed: "" } : patch;
}

export function offeredMode(mode: string, provider: AgentChatProvider | null): string {
  return onLadder(mode, (provider?.permission_modes ?? []).map((row) => row.id), provider?.default_permission_mode ?? "");
}

export function draftSessionInput(d: ComposerDraft, surface: AgentChatSurface, provider: AgentChatProvider | null): CreateSessionInput {
  return {
    provider: d.provider,
    ...(d.accountId ? { account_id: d.accountId } : {}),
    model: d.model,
    effort: d.effort,
    ...(d.speed ? { speed: d.speed } : {}),
    cwd: d.cwd || null,
    permission_mode: offeredMode(d.permissionMode, provider),
    surface,
    ...(d.computerId ? { computer_id: d.computerId } : {}),
  };
}
