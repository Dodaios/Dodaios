import type { QueryClient } from "@tanstack/react-query";
import { loadDeferredLocalePartition, loadLocaleChunk, type LocaleChunk } from "@/i18n";
import type { DeferredLocalePartition } from "@/i18n/localePartitions";
import type { SectionId } from "@/store/events";

type Loader = () => Promise<unknown>;
type DataWarmer = (client: QueryClient) => Promise<unknown>;

/**
 * Topic locale chunks and deferred partitions needed by each section so
 * hovering or pressing a nav button downloads JS + locale strings in parallel
 * instead of hitting a second waterfall after mount.
 */
const SECTION_LOCALE_CHUNKS: Partial<Record<SectionId, readonly LocaleChunk[]>> = {
  agents: ["society"],
  marketplace: ["marketplace"],
  memory: ["memory"],
  dictation: ["voice"],
  dictionary: ["voice"],
  "voice-language": ["voice"],
  "voice-api-keys": ["voice"],
  visualization: ["node_editors"],
  folio: ["folio"],
  factory: ["factory"],
  "learning-book": ["learning_book"],
  "self-build": ["self_build"],
  "self-improvement": ["self_improvement"],
  appshots: ["appshot_editor"],
  apikeys: ["providers"],
};

const SECTION_LOCALE_PARTITIONS: Partial<Record<SectionId, readonly DeferredLocalePartition[]>> = {
  "code-review": ["ide"],
  "agentic-ide": ["ide"],
  "agentic-ide-classic": ["ide"],
  "chat-workspace": ["ide"],
  plugins: ["extensions"],
  mcps: ["extensions"],
  skills: ["extensions"],
  clis: ["extensions"],
  "cli-test-hub": ["extensions"],
  marketplace: ["extensions"],
  agents: ["workspace"],
  memory: ["workspace"],
  docs: ["workspace"],
  board: ["workspace"],
  sessions: ["workspace"],
  visualization: ["workspace"],
  appshots: ["workspace", "settings"],
  settings: ["settings"],
  profile: ["settings"],
  languages: ["settings"],
  taskbar: ["settings"],
  "voice-shortcuts": ["settings"],
  socials: ["settings"],
  costs: ["settings"],
  feedback: ["settings"],
  "agent-instructions": ["settings"],
  apikeys: ["settings", "extensions"],
  telephony: ["settings", "extensions"],
  "telephony-setup": ["settings", "extensions"],
  dictation: ["misc"],
  dictionary: ["misc"],
  "voice-language": ["misc"],
  "voice-api-keys": ["misc"],
};

async function fetchJson(url: string): Promise<unknown> {
  const res = await fetch(url);
  if (!res.ok) {
    throw Object.assign(new Error(`HTTP ${res.status}`), { status: res.status });
  }
  return res.json();
}

const PREFETCH_STALE_MS = 30_000;

/**
 * Lightweight primary API data warmers run ONLY on explicit user navigation
 * intent (hover/focus/pointerdown), never on idle startup.
 */
const SECTION_DATA_WARMERS: Partial<Record<SectionId, DataWarmer>> = {
  plugins: (client) =>
    client.prefetchQuery({
      queryKey: ["marketplace-plugins"],
      queryFn: () => fetchJson("/api/marketplace/plugins"),
      staleTime: PREFETCH_STALE_MS,
    }),
  mcps: (client) =>
    client.prefetchQuery({
      queryKey: ["mcps"],
      queryFn: () => fetchJson("/api/mcps"),
      staleTime: PREFETCH_STALE_MS,
    }),
  clis: (client) =>
    client.prefetchQuery({
      queryKey: ["clis"],
      queryFn: () => fetchJson("/api/clis"),
      staleTime: PREFETCH_STALE_MS,
    }),
  visualization: (client) =>
    Promise.all([
      client.prefetchQuery({
        queryKey: ["nodes"],
        queryFn: () => fetchJson("/api/nodes"),
        staleTime: PREFETCH_STALE_MS,
      }),
      client.prefetchQuery({
        queryKey: ["outputs"],
        queryFn: async () => {
          const data = (await fetchJson("/api/outputs")) as
            | unknown[]
            | { sessions?: unknown[] };
          return Array.isArray(data) ? data : (data.sessions ?? []);
        },
        staleTime: PREFETCH_STALE_MS,
      }),
    ]),
  folio: (client) =>
    client.prefetchQuery({
      queryKey: ["folio", "overview"],
      queryFn: () => fetchJson("/api/folio/overview"),
      staleTime: PREFETCH_STALE_MS,
    }),
  profile: (client) =>
    client.prefetchQuery({
      queryKey: ["profile"],
      queryFn: () => fetchJson("/api/profile"),
      staleTime: 60_000,
      retry: false,
    }),
  sessions: (client) =>
    client.prefetchQuery({
      queryKey: ["sessions"],
      queryFn: () => fetchJson("/api/sessions?limit=100"),
      staleTime: PREFETCH_STALE_MS,
    }),
  "self-improvement": (client) =>
    client.prefetchQuery({
      queryKey: ["self-improvement", "overview"],
      queryFn: () => fetchJson("/api/self-improvement/overview"),
      staleTime: PREFETCH_STALE_MS,
    }),
  "self-build": (client) =>
    client.prefetchQuery({
      queryKey: ["self-build", "list"],
      queryFn: () => fetchJson("/api/self-build"),
      staleTime: PREFETCH_STALE_MS,
    }),
};

function warmSectionExtras(section: SectionId): void {
  // Appshots sits behind a second lazy boundary inside the Settings shell.
  // Start both code chunks together on intent, without requesting any media.
  if (section === "appshots") {
    void import("@/views/AppshotsView").catch(() => {
      // The lazy tab retries on navigation if this optional warm-up failed.
    });
  }
  const chunks = SECTION_LOCALE_CHUNKS[section];
  if (chunks) {
    for (const chunk of chunks) {
      void loadLocaleChunk(chunk).catch(() => {
        // Optional speculative locale warm-up; the view still calls useLocaleChunk.
      });
    }
  }
  const partitions = SECTION_LOCALE_PARTITIONS[section];
  if (partitions) {
    for (const partition of partitions) {
      void loadDeferredLocalePartition(partition).catch(() => {
        // Optional speculative partition warm-up; translate() still lazy-loads on demand.
      });
    }
  }
}

/** Register without executing: unopened windows must not warm every feature. */
export function createSectionPrefetcher(opts: { warmExtras?: boolean } = {}) {
  const loaders = new Map<SectionId, Loader>();
  const pending = new Map<Loader, Promise<void>>();
  let queryClient: QueryClient | null = null;
  const warmExtras = opts.warmExtras ?? false;

  const loadChunk = (section: SectionId): Promise<void> => {
    const loader = loaders.get(section);
    if (!loader) return Promise.resolve();
    const existing = pending.get(loader);
    if (existing) return existing;
    const request = Promise.resolve()
      .then(loader)
      .then(
        () => undefined,
        () => {
          // Speculation is optional. Navigation retries through React.lazy
          // and its error boundary; a failed warm-up must not poison it.
          pending.delete(loader);
        },
      );
    pending.set(loader, request);
    return request;
  };

  return {
    register(sections: readonly SectionId[], loader: Loader) {
      for (const section of sections) loaders.set(section, loader);
    },
    bindQueryClient(client: QueryClient | null) {
      queryClient = client;
    },
    /** Warm JS chunk + locale chunk only (zero API traffic; safe for gentle idle warm-up). */
    prefetchChunkOnly(section: SectionId): Promise<void> {
      if (warmExtras) warmSectionExtras(section);
      return loadChunk(section);
    },
    /** Warm JS chunk + locale chunk + primary React Query data in parallel on user intent. */
    prefetch(section: SectionId): Promise<void> {
      if (warmExtras) {
        warmSectionExtras(section);
        const warmer = SECTION_DATA_WARMERS[section];
        if (warmer && queryClient) {
          void warmer(queryClient).catch(() => {
            // Optional speculative data prefetch; the mounted view retries cleanly.
          });
        }
      }
      return loadChunk(section);
    },
  };
}

export const sectionPrefetch = createSectionPrefetcher({ warmExtras: true });
