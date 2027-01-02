import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type RefObject } from "react";

import type { ComposerChipFieldHandle } from "@/components/agentchat/ComposerChipField";
import { fetchTypeahead, type AgentChatSurface } from "@/lib/agentChatApi";
import { searchTools, type ToolChoice } from "@/components/agentchat/toolChoices";
import { nodeChipLabel } from "@/components/nodes/NodeRequestChip";
import { NODE_TYPES, type NodeType } from "@/components/nodes/nodeModel";
import { loadDeferredLocalePartition, loadLocaleChunk, translate, useT } from "@/i18n";
import {
  activeToken,
  applyPick,
  filterItems,
  filterMentionItems,
  isStaticTrigger,
  knownTokenSpans,
  rememberMention,
  tokenNames,
  type ActiveToken,
  type TokenSpan,
  type TypeaheadItem,
} from "@/components/agentchat/typeahead";

/** Short debounce for backend `@` refinement when the repo is truncated beyond the cached snapshot. */
const MENTION_REFINE_DEBOUNCE_MS = 25;
/** One fetched `/` or `$` list is fresh for this long before background revalidation. */
const STATIC_FRESH_TTL_MS = 30_000;
/** Stale `/` or `$` lists still render instantaneously while revalidating in the background. */
const STATIC_STALE_TTL_MS = 300_000;
/** Cached `@` snapshots follow the same stale-while-revalidate cadence. */
const MENTION_FRESH_TTL_MS = 30_000;
const MENTION_STALE_TTL_MS = 300_000;
/** A `/` or `$` list is read whole and filtered here, however long the CLI's list is. */
const STATIC_LIST_LIMIT = 1000;
/** Initial `@` snapshot size prefetched per folder so `@` opens in <1ms with instant local filtering. */
const MENTION_BASE_LIMIT = 200;
/** Cap rendered `@` rows to match backend limit and keep Chrome DOM paint under 5ms. */
const MENTION_DISPLAY_LIMIT = 40;
/** Gentle idle delay after mount/seat switch before prefetching, so thread switches stay smooth. */
const PREFETCH_IDLE_DELAY_MS = 180;
/** Bounded module-level cache limits so switching threads/repos stays instant without unbounded RAM. */
const MAX_STATIC_CACHE = 32;
const MAX_MENTION_CACHE = 96;

interface StaticCacheEntry {
  at: number;
  items: TypeaheadItem[];
}

interface MentionCacheEntry {
  at: number;
  items: TypeaheadItem[];
  truncated: boolean;
}

const staticCache = new Map<string, StaticCacheEntry>();
const staticInflight = new Map<string, Promise<TypeaheadItem[]>>();
const mentionCache = new Map<string, MentionCacheEntry>();
const mentionInflight = new Map<string, Promise<MentionCacheEntry>>();

function setBounded<K, V>(map: Map<K, V>, key: K, value: V, max: number): void {
  if (map.has(key)) map.delete(key);
  else if (map.size >= max) {
    const oldest = map.keys().next().value;
    if (oldest !== undefined) map.delete(oldest);
  }
  map.set(key, value);
}

/** Drop all module-level typeahead caches (used by unit tests for clean isolation). */
export function resetTypeaheadCache(): void {
  staticCache.clear();
  staticInflight.clear();
  mentionCache.clear();
  mentionInflight.clear();
}

export interface ComposerTypeahead {
  open: boolean;
  token: ActiveToken | null;
  items: TypeaheadItem[];
  loading: boolean;
  activeIndex: number;
  setActiveIndex: (index: number) => void;
  /** Re-read the caret; call after any change, click or arrow key in the box. */
  refresh: () => void;
  /** Returns true when the key was the list's — the caller must then stop. */
  onKeyDown: (ev: KeyboardEvent<HTMLElement>) => boolean;
  pick: (item: TypeaheadItem) => void;
  /** Escape: hide the list for this token until the token changes. */
  close: () => void;
  /** Focus left the box: hide the list; it comes back with the next caret move. */
  blur: () => void;
  /**
   * The words of a text this seat will act on (its slash command, its skills,
   * picked mentions); the text box draws them in the command colour.
   */
  tokenSpans: (text: string) => TokenSpan[];
}

interface Seat {
  surface: AgentChatSurface;
  provider: string;
  cwd: string;
  triggers: readonly string[];
  /** Commands owned by the IDE. Native skill lists still belong to the runner. */
  commands?: readonly (TypeaheadItem & { open: (before: string, after: string) => void })[];
  /** The Jarvis chat's model and permission stance — what its tool catalog is read for. */
  model?: string;
  stance?: string;
  /** The box can hold a node-type chip: `@` lists the node types too. */
  nodes?: boolean;
}

/**
 * The node types as `@` rows ("Dodaios Slides"), matched by name like the Add
 * menu's "Nodes" section. A pick sets the type's chip, not a word.
 */
export function nodeTypeMentions(query: string): TypeaheadItem[] {
  const words = query.trim().toLowerCase();
  return NODE_TYPES.flatMap((type) => {
    const label = nodeChipLabel(translate, type);
    const name = translate(`nodes.type.${type}`);
    const value = name.toLowerCase().replace(/\s+/g, "-");
    if (words && !label.toLowerCase().includes(words) && !type.includes(words) && !"nodes".startsWith(words)) return [];
    return [{ value, label, hint: translate(`nodes.new.about.${type}`), kind: "node", group: "nodes", nodeType: type }];
  });
}

async function jarvisMentions(seat: Seat, query: string, signal: AbortSignal): Promise<TypeaheadItem[]> {
  const [agents, tools] = await Promise.allSettled([
    fetchTypeahead({ surface: seat.surface, provider: seat.provider, cwd: seat.cwd, trigger: "@", q: query }, signal),
    searchTools(
      { provider: seat.provider, model: seat.model ?? "", cwd: seat.cwd, stance: seat.stance ?? "ask", q: query },
      signal,
    ),
    // The curated tools' plain names (browseToolRows) live in this chunk, the node types' in the partition.
    loadLocaleChunk("chat_tools"),
    seat.nodes ? loadDeferredLocalePartition("workspace") : undefined,
  ]);
  if (signal.aborted) throw new DOMException("aborted", "AbortError");
  if (agents.status === "rejected" && tools.status === "rejected") throw agents.reason;
  const toolItems =
    tools.status === "fulfilled"
      ? (await import("./toolTypeahead")).toolTypeaheadItems(tools.value.items, query)
      : [];
  if (signal.aborted) throw new DOMException("aborted", "AbortError");
  return [
    ...(agents.status === "fulfilled" ? agents.value.items : []),
    ...(seat.nodes ? nodeTypeMentions(query) : []),
    ...toolItems,
  ];
}

function readStaticShared(wanted: Seat, staticTrigger: string, key: string): Promise<TypeaheadItem[]> {
  const cached = staticCache.get(key);
  if (cached && Date.now() - cached.at < STATIC_FRESH_TTL_MS) return Promise.resolve(cached.items);
  const running = staticInflight.get(key);
  if (running) return running;
  const request = fetchTypeahead({
    surface: wanted.surface,
    provider: wanted.provider,
    cwd: wanted.cwd,
    trigger: staticTrigger,
    q: "",
    limit: STATIC_LIST_LIMIT,
  })
    .then((res) => {
      setBounded(staticCache, key, { at: Date.now(), items: res.items }, MAX_STATIC_CACHE);
      return res.items;
    })
    .finally(() => {
      staticInflight.delete(key);
    });
  staticInflight.set(key, request);
  return request;
}

function readMentionBaseShared(wanted: Seat, seatKey: string): Promise<MentionCacheEntry> {
  const key = `@|${seatKey}|`;
  const cached = mentionCache.get(key);
  if (cached && Date.now() - cached.at < MENTION_FRESH_TTL_MS) return Promise.resolve(cached);
  const running = mentionInflight.get(key);
  if (running) return running;
  const request = fetchTypeahead({
    surface: wanted.surface,
    provider: wanted.provider,
    cwd: wanted.cwd,
    trigger: "@",
    q: "",
    limit: MENTION_BASE_LIMIT,
  })
    .then((res) => {
      const entry: MentionCacheEntry = { at: Date.now(), items: res.items, truncated: res.truncated };
      setBounded(mentionCache, key, entry, MAX_MENTION_CACHE);
      return entry;
    })
    .finally(() => {
      mentionInflight.delete(key);
    });
  mentionInflight.set(key, request);
  return request;
}

/**
 * The typeahead's state machine for one text box.
 *
 * Module-level stale-while-revalidate caches keep `/` , `$` and `@` instant
 * (<10ms) across every provider and thread switch:
 * - On idle after seat/folder mount, `/` , `$` and `@` (top 200 entries) are
 *   quietly prefetched so the first keystroke already hits warm RAM.
 * - Cached lists are read synchronously during render (zero "Looking…" flash).
 * - Typing after `@` filters the cached snapshot synchronously in <1ms; when
 *   the folder has more files than the snapshot (`truncated: true`), a fast
 *   25ms background request refines from the warm backend index.
 */
export function useComposerTypeahead(
  textareaRef: RefObject<HTMLTextAreaElement | null>,
  value: string,
  setValue: (next: string) => void,
  seat: Seat,
  fieldRef?: RefObject<ComposerChipFieldHandle | null>,
  /** A node type was picked from the `@` list: set its chip. */
  onNodeType?: (type: NodeType) => void,
  /** A catalog tool was picked in a plain text box, which cannot hold its chip. */
  onChoice?: (choice: ToolChoice) => void,
): ComposerTypeahead {
  const t = useT();
  const [token, setToken] = useState<ActiveToken | null>(null);
  const [fetched, setFetched] = useState<{ key: string; items: TypeaheadItem[] } | null>(null);
  const [loading, setLoading] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const [cacheVersion, setCacheVersion] = useState(0);
  const dismissedStart = useRef<number | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const seatRef = useRef(seat);
  seatRef.current = seat;

  const bumpCache = useCallback(() => setCacheVersion((v) => v + 1), []);

  const refresh = useCallback(() => {
    const draft = fieldRef?.current?.getDraft();
    const box = textareaRef.current;
    const text = draft?.text ?? box?.value;
    if (text == null) {
      setToken(null);
      return;
    }
    const caret = draft?.caret ?? box?.selectionStart ?? text.length;
    const current = seatRef.current;
    const next = activeToken(text, caret, current.commands ? [...current.triggers, "$"] : current.triggers);
    if (next && dismissedStart.current === next.start) {
      setToken(null);
      return;
    }
    if (next === null) dismissedStart.current = null;
    setToken((prev) =>
      prev && next && prev.trigger === next.trigger && prev.start === next.start && prev.query === next.query
        ? prev
        : next,
    );
  }, [textareaRef, fieldRef]);

  // The value can change under the box without a key (dictation, a paste
  // rescue, a pick); the caret is read afterwards so the token follows.
  useEffect(() => {
    refresh();
  }, [value, refresh]);

  const seatKey = `${seat.surface}|${seat.provider}|${seat.cwd}|${seat.model ?? ""}|${seat.stance ?? ""}`;
  const triggersKey = seat.triggers.join(",");
  const trigger = token?.trigger ?? null;
  const localMenu = trigger === "$" && !!seat.commands;
  const query = token?.query ?? "";
  const requestKey = trigger ? `${trigger}|${seatKey}|${isStaticTrigger(trigger) ? "" : query}` : "";

  const readStatic = useCallback(
    (wanted: Seat, staticTrigger: string, key: string): Promise<TypeaheadItem[]> =>
      readStaticShared(wanted, staticTrigger, key).then((items) => {
        bumpCache();
        return items;
      }),
    [bumpCache],
  );

  // Idle prefetch: warm static lists ("/", "$") and the base "@" snapshot
  // shortly after a thread or provider becomes active so the first keystroke
  // hits RAM in <1ms without competing with thread switch rendering.
  useEffect(() => {
    if (!triggersKey) return;
    const wanted = seatRef.current;
    if (!wanted.triggers.length) return;
    const timer = window.setTimeout(() => {
      for (const t of wanted.triggers) {
        if (isStaticTrigger(t)) {
          const key = `${t}|${seatKey}`;
          const cached = staticCache.get(key);
          if (!cached || Date.now() - cached.at >= STATIC_FRESH_TTL_MS) {
            readStaticShared(wanted, t, key)
              .then(() => bumpCache())
              .catch(() => undefined);
          }
        } else if (t === "@" && wanted.surface !== "jarvis") {
          const baseKey = `@|${seatKey}|`;
          const cached = mentionCache.get(baseKey);
          if (!cached || Date.now() - cached.at >= MENTION_FRESH_TTL_MS) {
            readMentionBaseShared(wanted, seatKey)
              .then(() => bumpCache())
              .catch(() => undefined);
          }
        }
      }
    }, PREFETCH_IDLE_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [seatKey, triggersKey, bumpCache]);

  // Synchronous cache lookup during render: zero-frame hit when warm or stale.
  const immediate = useMemo((): { items: TypeaheadItem[]; complete: boolean; fresh: boolean } | null => {
    // Depend on cacheVersion so background completions immediately refresh render.
    void cacheVersion;
    if (!trigger) return null;
    const now = Date.now();
    if (isStaticTrigger(trigger)) {
      const cached = staticCache.get(`${trigger}|${seatKey}`);
      if (cached && now - cached.at < STATIC_STALE_TTL_MS) {
        return {
          items: filterItems(cached.items, query, t),
          complete: true,
          fresh: now - cached.at < STATIC_FRESH_TTL_MS,
        };
      }
      if (fetched?.key === requestKey) {
        return { items: filterItems(fetched.items, query, t), complete: true, fresh: false };
      }
      return null;
    }
    if (trigger === "@") {
      const exactKey = `@|${seatKey}|${query}`;
      const exact = mentionCache.get(exactKey);
      if (exact && now - exact.at < MENTION_STALE_TTL_MS) {
        return {
          items: exact.items,
          complete: true,
          fresh: now - exact.at < MENTION_FRESH_TTL_MS,
        };
      }
      if (query) {
        const base = mentionCache.get(`@|${seatKey}|`);
        if (base && now - base.at < MENTION_STALE_TTL_MS) {
          const filtered = filterMentionItems(base.items, query);
          const complete = !base.truncated && seat.surface !== "jarvis";
          return {
            items: filtered,
            complete,
            fresh: complete && now - base.at < MENTION_FRESH_TTL_MS,
          };
        }
      }
    }
    return null;
  }, [trigger, query, seatKey, seat.surface, cacheVersion, fetched, requestKey, t]);

  useEffect(() => {
    if (!trigger || localMenu) {
      abortRef.current?.abort();
      setLoading(false);
      return;
    }
    const wanted = seatRef.current;
    const now = Date.now();

    if (isStaticTrigger(trigger)) {
      const key = `${trigger}|${seatKey}`;
      const cached = staticCache.get(key);
      if (cached && now - cached.at < STATIC_FRESH_TTL_MS) {
        setLoading(false);
        return;
      }
      const hasStale = Boolean(cached && now - cached.at < STATIC_STALE_TTL_MS);
      const controller = new AbortController();
      abortRef.current?.abort();
      abortRef.current = controller;
      if (!hasStale) setLoading(true);
      readStatic(wanted, trigger, key)
        .then((rows) => {
          if (controller.signal.aborted) return;
          setFetched({ key: requestKey, items: rows });
          setLoading(false);
        })
        .catch(() => {
          if (controller.signal.aborted) return;
          if (!hasStale) setFetched({ key: requestKey, items: [] });
          setLoading(false);
        });
      return () => {
        controller.abort();
      };
    }

    // Mention ("@") trigger
    const exactKey = `@|${seatKey}|${query}`;
    const exact = mentionCache.get(exactKey);
    if (exact && now - exact.at < MENTION_FRESH_TTL_MS) {
      setLoading(false);
      return;
    }
    const base = mentionCache.get(`@|${seatKey}|`);
    const baseFresh = Boolean(base && now - base.at < MENTION_FRESH_TTL_MS);
    const baseUsable = Boolean(base && now - base.at < MENTION_STALE_TTL_MS);
    if (query && baseUsable && base && !base.truncated && wanted.surface !== "jarvis") {
      // Entire folder is already in RAM; no backend call needed for filtering.
      setLoading(false);
      if (!baseFresh) {
        readMentionBaseShared(wanted, seatKey)
          .then(() => bumpCache())
          .catch(() => undefined);
      }
      return;
    }

    const hasInstantPreview =
      Boolean(exact && now - exact.at < MENTION_STALE_TTL_MS) ||
      Boolean(query && baseUsable && base && filterMentionItems(base.items, query).length > 0);

    const controller = new AbortController();
    abortRef.current?.abort();
    abortRef.current = controller;
    if (!hasInstantPreview) setLoading(true);

    // Empty "@" or empty local preview fires immediately (0ms);
    // typed queries with instant local hits use a short 25ms debounce for refinement.
    const delay = query && hasInstantPreview ? MENTION_REFINE_DEBOUNCE_MS : 0;
    const timer = window.setTimeout(() => {
      const request: Promise<MentionCacheEntry> =
        wanted.surface === "jarvis" && trigger === "@"
          ? jarvisMentions(wanted, query, controller.signal).then((items) => ({
              at: Date.now(),
              items,
              truncated: false,
            }))
          : !query
            ? readMentionBaseShared(wanted, seatKey)
            : fetchTypeahead(
                { surface: wanted.surface, provider: wanted.provider, cwd: wanted.cwd, trigger, q: query },
                controller.signal,
              ).then((res) => ({ at: Date.now(), items: res.items, truncated: res.truncated }));
      request
        .then((entry) => {
          if (controller.signal.aborted) return;
          setBounded(mentionCache, exactKey, entry, MAX_MENTION_CACHE);
          setFetched({ key: requestKey, items: entry.items });
          setLoading(false);
          bumpCache();
        })
        .catch(() => {
          if (controller.signal.aborted) return;
          if (!hasInstantPreview) setFetched({ key: requestKey, items: [] });
          setLoading(false);
        });
    }, delay);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [trigger, query, seatKey, requestKey, readStatic, bumpCache, localMenu]);

  // A draft that already opens with a command (restored after a thread
  // switch, dictated, pasted) reads the list too, so the command is known
  // without the caret ever sitting in it.
  const opensWithSlash = seat.triggers.includes("/") && /^\s*\/\S/.test(value);
  const namesSkill = seat.triggers.includes("$") && /(^|\s)\$\S/.test(value);
  const slashList = staticCache.get(`/|${seatKey}`)?.items;
  const skillList = staticCache.get(`$|${seatKey}`)?.items;
  // While a needed list is still missing, every change of the text asks
  // again: a first read can fail (the CLI starting up) and must not leave the
  // command uncoloured for good.
  const missing = (opensWithSlash && !slashList) || (namesSkill && !skillList);
  const retryOn = missing ? value : null;
  useEffect(() => {
    const wanted = seatRef.current;
    for (const [needed, staticTrigger] of [
      [opensWithSlash, "/"],
      [namesSkill, "$"],
    ] as const) {
      if (!needed) continue;
      readStatic(wanted, staticTrigger, `${staticTrigger}|${seatKey}`).catch(() => undefined);
    }
  }, [opensWithSlash, namesSkill, seatKey, readStatic, retryOn]);

  const known = useMemo(
    () => ({ slash: tokenNames(slashList ?? []), skills: tokenNames(skillList ?? []) }),
    [slashList, skillList, cacheVersion],
  );
  const triggers = seat.triggers;
  const tokenSpans = useCallback(
    (text: string) => knownTokenSpans(text, triggers, known),
    [triggers, known],
  );

  const items = useMemo(() => {
    if (!trigger) return [];
    if (localMenu) return filterItems(seat.commands ?? [], query);
    if (immediate) {
      return trigger === "@" && immediate.items.length > MENTION_DISPLAY_LIMIT
        ? immediate.items.slice(0, MENTION_DISPLAY_LIMIT)
        : immediate.items;
    }
    if (fetched && fetched.key === requestKey) {
      return trigger === "@" && fetched.items.length > MENTION_DISPLAY_LIMIT
        ? fetched.items.slice(0, MENTION_DISPLAY_LIMIT)
        : fetched.items;
    }
    return [];
  }, [trigger, immediate, fetched, requestKey, query, localMenu, seat.commands]);

  const effectiveLoading = !localMenu && Boolean(trigger) && loading && !immediate?.complete && items.length === 0;

  // A new query starts at the top; a longer list never leaves the highlight past its end.
  useEffect(() => {
    setActiveIndex(0);
  }, [trigger, query]);
  useEffect(() => {
    if (activeIndex >= items.length) setActiveIndex(Math.max(0, items.length - 1));
  }, [items.length, activeIndex]);

  const close = useCallback(() => {
    if (token) dismissedStart.current = token.start;
    setToken(null);
  }, [token]);

  const blur = useCallback(() => setToken(null), []);

  const pick = useCallback(
    (item: TypeaheadItem) => {
      const box = textareaRef.current;
      const field = fieldRef?.current;
      if (!token) return;
      const command = seatRef.current.commands?.find((entry) => entry === item);
      if (command) {
        setToken(null);
        const text = box?.value ?? value;
        command.open(text.slice(0, token.start), text.slice(token.end));
        return;
      }
      if (item.nodeType) {
        // The typed `@word` goes; the chip in front of the box says it instead.
        const text = field?.getDraft().text ?? box?.value ?? value;
        const rest = (text.slice(0, token.start) + text.slice(token.end)).replace(/^\s+/, "");
        setValue(rest);
        field?.hydrate(rest, field.getDraft().choices);
        dismissedStart.current = null;
        setToken(null);
        onNodeType?.(item.nodeType);
        window.requestAnimationFrame(() => field?.focus());
        return;
      }
      // A picked file, folder or name is a real one: it keeps the command colour.
      if (token.trigger === "@" && !item.choice) rememberMention(item.value);
      const applied = applyPick(field?.getDraft().text ?? box?.value ?? value, token, item);
      setValue(applied.text);
      // A catalog tool joins the draft's choices, so hydrating turns its
      // `@tag` into the brand chip the turn sends as a selection.
      if (field) {
        const choices = field.getDraft().choices;
        const chosen = item.choice;
        field.hydrate(applied.text, chosen && !choices.some((c) => c.id === chosen.id) ? [...choices, chosen] : choices);
      } else if (item.choice) {
        onChoice?.(item.choice);
      }
      dismissedStart.current = null;
      setToken(null);
      window.requestAnimationFrame(() => {
        const el = textareaRef.current;
        if (el) {
          el.focus();
          el.setSelectionRange(applied.caret, applied.caret);
        } else {
          field?.focus();
        }
        if (item.kind === "folder") refresh();
      });
    },
    [token, textareaRef, fieldRef, value, setValue, refresh, onNodeType, onChoice],
  );

  const open = Boolean(token) && (effectiveLoading || items.length > 0 || (query.length > 0 && !localMenu));

  const onKeyDown = useCallback(
    (ev: KeyboardEvent<HTMLElement>): boolean => {
      if (!token || !open) return false;
      switch (ev.key) {
        case "ArrowDown":
          ev.preventDefault();
          if (items.length) setActiveIndex((i) => (i + 1) % items.length);
          return true;
        case "ArrowUp":
          ev.preventDefault();
          if (items.length) setActiveIndex((i) => (i - 1 + items.length) % items.length);
          return true;
        case "Enter":
        case "Tab": {
          if (ev.shiftKey && ev.key === "Enter") return false;
          // Enter that confirms an IME conversion belongs to the IME, not to the list.
          if (ev.nativeEvent?.isComposing) return false;
          const item = items[activeIndex];
          if (!item) {
            // Nothing to pick: Tab does nothing, Enter falls through to send.
            return ev.key === "Tab";
          }
          ev.preventDefault();
          pick(item);
          return true;
        }
        case "Escape":
          ev.preventDefault();
          close();
          return true;
        default:
          return false;
      }
    },
    [token, open, items, activeIndex, pick, close],
  );

  return {
    open,
    token,
    items,
    loading: effectiveLoading,
    activeIndex,
    setActiveIndex,
    refresh,
    onKeyDown,
    pick,
    close,
    blur,
    tokenSpans,
  };
}
