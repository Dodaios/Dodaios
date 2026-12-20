import { create } from "zustand";

import { showCodingThreads } from "@/components/agentic/threads/openCodingThread";
import { loadDeferredLocalePartition } from "@/i18n";
import { hasEmbeddedDesktopBridge } from "@/lib/embeddedDesktop";
import { IDE_SECTIONS } from "@/lib/ideSections";
import { openExternalUrl } from "@/lib/openExternal";
import { useEventStore } from "@/store/events";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import { pullRequestOfUrl, usePullRequestPanelStore, type PullRequestRef } from "@/store/idePullRequest";
import { prefetchDetail } from "@/views/codeReview/api";

export interface IdeBrowserLink {
  id: number;
  url: string;
}

interface IdeBrowserLinkState {
  /** The newest link waiting for the Browser tab; a newer click replaces it. */
  pending: IdeBrowserLink | null;
  request: (url: string) => void;
  /** The Browser tab took the link with this id. */
  take: (id: number) => void;
}

let nextId = 1;

export const useIdeBrowserLinkStore = create<IdeBrowserLinkState>((set, get) => ({
  pending: null,
  request: (url) => set({ pending: { id: nextId++, url } }),
  take: (id) => {
    if (get().pending?.id === id) set({ pending: null });
  },
}));

/** Where a clicked web link opens: the person is asked, or their choice is remembered. */
export type LinkOpening = "ask" | "app" | "browser";

const LINK_OPENING_KEY = "dodaios.links.openIn";

function storedLinkOpening(): LinkOpening {
  try {
    const value = localStorage.getItem(LINK_OPENING_KEY);
    return value === "app" || value === "browser" ? value : "ask";
  } catch {
    return "ask";
  }
}

interface LinkChoiceState {
  preference: LinkOpening;
  setPreference: (next: LinkOpening) => void;
  /** The link waiting for the person to pick where it opens. */
  asking: { url: string; done: (opened: boolean) => void } | null;
}

export const useLinkChoiceStore = create<LinkChoiceState>((set) => ({
  preference: storedLinkOpening(),
  setPreference: (next) => {
    set({ preference: next });
    try {
      localStorage.setItem(LINK_OPENING_KEY, next);
    } catch {
      /* blocked storage: the choice holds for this window only */
    }
  },
  asking: null,
}));

function isWebAddress(url: string): boolean {
  try {
    const parsed = new URL(url);
    return (parsed.protocol === "http:" || parsed.protocol === "https:") && !!parsed.host;
  } catch {
    return false;
  }
}

/**
 * Whether a web link can open inside the app. Only the desktop window has
 * the choice: in a browser tab the person's own browser is already here.
 */
export function canOpenLinksInApp(): boolean {
  return hasEmbeddedDesktopBridge();
}

/**
 * Show `url` in the IDE side panel's Browser tab. The panel lives in the
 * coding view, so a link clicked on another page brings that view forward.
 */
export function showInIdeBrowser(url: string): boolean {
  useIdeBrowserLinkStore.getState().request(url);
  if (!IDE_SECTIONS.includes(useEventStore.getState().activeSection)) showCodingThreads();
  useIdeSidePanelStore.getState().openTab("browser");
  return true;
}

/** Show a GitHub pull request in the side panel's own Pull request tab. */
export function showPullRequest(ref: PullRequestRef): boolean {
  prefetchDetail(ref);
  usePullRequestPanelStore.getState().show(ref);
  if (!IDE_SECTIONS.includes(useEventStore.getState().activeSection)) showCodingThreads();
  useIdeSidePanelStore.getState().openTab("pull-request");
  return true;
}

/**
 * Open a link the person clicked. A GitHub pull request opens in the side
 * panel's Pull request tab, where it can be reviewed and merged; any other web
 * address goes to {@link openWebLink}.
 */
export async function openLink(url: string): Promise<boolean> {
  if (!url) return false;
  const pullRequest = pullRequestOfUrl(url);
  return pullRequest ? showPullRequest(pullRequest) : openWebLink(url);
}

/**
 * Open a web page: in the app's own browser or in the person's default
 * browser, as they choose each time or chose once for good (Settings, App).
 * Outside the desktop window, and for anything that is not a web address, it
 * opens in the browser as before.
 *
 * Resolves false only when no browser could be reached; a choice the person
 * cancelled is no failure.
 */
export async function openWebLink(url: string): Promise<boolean> {
  if (!url) return false;
  if (!canOpenLinksInApp() || !isWebAddress(url)) return openExternalUrl(url);
  const { preference } = useLinkChoiceStore.getState();
  if (preference === "app") return showInIdeBrowser(url);
  if (preference === "browser") return openExternalUrl(url);
  // The dialog's words live with the setting's, outside the startup strings.
  await loadDeferredLocalePartition("settings");
  return new Promise((done) => {
    useLinkChoiceStore.getState().asking?.done(true);
    useLinkChoiceStore.setState({ asking: { url, done } });
  });
}

/** The person picked where the waiting link opens; `remember` makes it the default. */
export function chooseLinkOpening(where: "app" | "browser", remember: boolean): void {
  const store = useLinkChoiceStore.getState();
  const asking = store.asking;
  if (!asking) return;
  useLinkChoiceStore.setState({ asking: null });
  if (remember) store.setPreference(where);
  if (where === "app") asking.done(showInIdeBrowser(asking.url));
  else void openExternalUrl(asking.url).then(asking.done);
}

export function cancelLinkChoice(): void {
  const asking = useLinkChoiceStore.getState().asking;
  useLinkChoiceStore.setState({ asking: null });
  asking?.done(true);
}
