import { create } from "zustand";

/**
 * The pull request the IDE side panel's Pull request tab shows, and the ones
 * opened before it. A click on a GitHub pull request link anywhere in the app
 * lands here instead of a browser. Kept in localStorage so the tab comes back
 * on the same pull request after a reload; blocked storage only loses that.
 */
export interface PullRequestRef {
  repo: string;
  number: number;
}

const KEY = "dodaios.agenticIde.pullRequest.v1";
const MAX_RECENT = 8;
const REPO = /^[A-Za-z0-9][A-Za-z0-9-]*\/[A-Za-z0-9._-]+$/;
const URL_FORM = /^https:\/\/github\.com\/([A-Za-z0-9][A-Za-z0-9-]*\/[A-Za-z0-9._-]+)\/pull\/([1-9]\d{0,9})(?:\/(?:files|commits|checks|changes))?\/?(?:[?#].*)?$/i;
const SHORT_FORM = /^([A-Za-z0-9][A-Za-z0-9-]*\/[A-Za-z0-9._-]+)#([1-9]\d{0,9})$/;

function valid(ref: Partial<PullRequestRef> | null | undefined): ref is PullRequestRef {
  return !!ref && typeof ref.repo === "string" && REPO.test(ref.repo)
    && ![".", ".."].includes(ref.repo.split("/")[1])
    && typeof ref.number === "number" && Number.isSafeInteger(ref.number) && ref.number > 0;
}

/** A GitHub pull request address (or `owner/repo#12`), or null for anything else. */
export function pullRequestOfUrl(raw: string): PullRequestRef | null {
  const text = raw.trim();
  const match = URL_FORM.exec(text) ?? SHORT_FORM.exec(text);
  const ref = match ? { repo: match[1], number: Number(match[2]) } : null;
  return valid(ref) ? ref : null;
}

export const samePullRequest = (a: PullRequestRef | null, b: PullRequestRef | null) =>
  !!a && !!b && a.number === b.number && a.repo.toLowerCase() === b.repo.toLowerCase();

function stored(): { current: PullRequestRef | null; recent: PullRequestRef[] } {
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) ?? "null") as { current?: unknown; recent?: unknown } | null;
    const recent = Array.isArray(raw?.recent) ? raw.recent.filter(valid).slice(0, MAX_RECENT) : [];
    return { current: valid(raw?.current as PullRequestRef) ? raw?.current as PullRequestRef : null, recent };
  } catch {
    return { current: null, recent: [] };
  }
}

interface PullRequestPanelState {
  current: PullRequestRef | null;
  recent: PullRequestRef[];
  show: (ref: PullRequestRef) => void;
  clear: () => void;
}

export const usePullRequestPanelStore = create<PullRequestPanelState>((set, get) => {
  const save = (current: PullRequestRef | null, recent: PullRequestRef[]) => {
    set({ current, recent });
    try {
      localStorage.setItem(KEY, JSON.stringify({ current, recent }));
    } catch {
      /* a convenience only: the tab still shows it in this window */
    }
  };
  return {
    ...stored(),
    show: (ref) => {
      const recent = [ref, ...get().recent.filter((entry) => !samePullRequest(entry, ref))].slice(0, MAX_RECENT);
      save({ repo: ref.repo, number: ref.number }, recent);
    },
    clear: () => save(null, get().recent),
  };
});
