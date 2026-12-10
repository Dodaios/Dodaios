import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type RefObject } from "react";

import type { ComposerChipFieldHandle } from "@/components/agentchat/ComposerChipField";
import { fetchTypeahead, type AgentChatSurface } from "@/lib/agentChatApi";
import { searchTools } from "@/components/agentchat/toolChoices";
import { nodeChipLabel } from "@/components/nodes/NodeRequestChip";
import { NODE_TYPES, type NodeType } from "@/components/nodes/nodeModel";
import { loadLocaleChunk, translate } from "@/i18n";
import {
  activeToken,
  applyPick,
  filterItems,
  isStaticTrigger,
  knownTokenSpans,
  rememberMention,
  tokenNames,
  type ActiveToken,
  type TokenSpan,
  type TypeaheadItem,
} from "@/components/agentchat/typeahead";

/** How long the box waits after a keystroke before asking for `@` matches. */
const MENTION_DEBOUNCE_MS = 120;
/** One fetched `/` or `$` list stands this long before it is read again. */
const STATIC_LIST_TTL_MS = 15_000;
/** A `/` or `$` list is read whole and filtered here, however long the CLI's list is. */
const STATIC_LIST_LIMIT = 1000;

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
  /** The Jarvis chat's model and permission stance — what its tool catalog is read for. */
  model?: string;
  stance?: string;
  /** The box can hold a node-type chip: `@` lists the node types too. */
  nodes?: boolean;
}

/**
 * The Jarvis chat's `@` list: the agents the backend names, then the plugins
 * and tools the Add menu offers. Either half failing leaves the other.
 */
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
  const [, agents, tools] = await Promise.allSettled([
    // The curated tools' plain names (browseToolRows) live in this chunk.
    loadLocaleChunk("chat_tools"),
    fetchTypeahead({ surface: seat.surface, provider: seat.provider, cwd: seat.cwd, trigger: "@", q: query }, signal),
    searchTools(
      { provider: seat.provider, model: seat.model ?? "", cwd: seat.cwd, stance: seat.stance ?? "ask", q: query },
      signal,
    ),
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

/**
 * The typeahead's state machine for one text box.
 *
 * The caret decides everything: whenever it sits in a token a trigger opens
 * (`typeahead.ts`), the list for that trigger is shown, filtered by what was
 * typed after it. `/` and `$` lists are read once per seat and folder and
 * filtered here; `@` asks the backend per keystroke, because the folder's
 * file list is too large to ship. The same `/` and `$` lists say which words
 * of the draft are real commands (`tokenSpans`), so a draft that already holds
 * one reads its list without waiting for the caret. On the Jarvis surface `@` also reads the
 * tool catalog, and picking a tool writes its chip, not a bare word. Escape dismisses the list for THIS token
 * only — a `/` typed on purpose as text must not keep re-opening, and the
 * next token opens as usual.
 */
export function useComposerTypeahead(
  textareaRef: RefObject<HTMLTextAreaElement | null>,
  value: string,
  setValue: (next: string) => void,
  seat: Seat,
  fieldRef?: RefObject<ComposerChipFieldHandle | null>,
  /** A node type was picked from the `@` list: set its chip. */
  onNodeType?: (type: NodeType) => void,
): ComposerTypeahead {
  const [token, setToken] = useState<ActiveToken | null>(null);
  const [rawItems, setRawItems] = useState<TypeaheadItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const dismissedStart = useRef<number | null>(null);
  const staticCache = useRef(new Map<string, { at: number; items: TypeaheadItem[] }>());
  const staticInflight = useRef(new Map<string, Promise<TypeaheadItem[]>>());
  /** The `/` and `$` lists read so far, by `trigger|seat` (what `tokenSpans` knows). */
  const [staticLists, setStaticLists] = useState<Record<string, TypeaheadItem[]>>({});
  const abortRef = useRef<AbortController | null>(null);
  const seatRef = useRef(seat);
  seatRef.current = seat;

  const refresh = useCallback(() => {
    const draft = fieldRef?.current?.getDraft();
    const box = textareaRef.current;
    const text = draft?.text ?? box?.value;
    if (text == null) {
      setToken(null);
      return;
    }
    const caret = draft?.caret ?? box?.selectionStart ?? text.length;
    const next = activeToken(text, caret, seatRef.current.triggers);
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
  const trigger = token?.trigger ?? null;
  const query = token?.query ?? "";

  /** One seat's whole `/` or `$` list: the cached one while it is fresh, else one request. */
  const readStatic = useCallback((wanted: Seat, staticTrigger: string, key: string): Promise<TypeaheadItem[]> => {
    const cached = staticCache.current.get(key);
    if (cached && Date.now() - cached.at < STATIC_LIST_TTL_MS) return Promise.resolve(cached.items);
    const running = staticInflight.current.get(key);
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
        staticCache.current.set(key, { at: Date.now(), items: res.items });
        setStaticLists((prev) => (prev[key] === res.items ? prev : { ...prev, [key]: res.items }));
        return res.items;
      })
      .finally(() => {
        staticInflight.current.delete(key);
      });
    staticInflight.current.set(key, request);
    return request;
  }, []);

  useEffect(() => {
    if (!trigger) {
      abortRef.current?.abort();
      setLoading(false);
      return;
    }
    const wanted = seatRef.current;
    const key = `${trigger}|${seatKey}`;
    if (isStaticTrigger(trigger)) {
      const cached = staticCache.current.get(key);
      if (cached && Date.now() - cached.at < STATIC_LIST_TTL_MS) {
        setRawItems(cached.items);
        setLoading(false);
        return;
      }
    }
    const controller = new AbortController();
    abortRef.current?.abort();
    abortRef.current = controller;
    setLoading(true);
    const timer = window.setTimeout(
      () => {
        const request: Promise<TypeaheadItem[]> = isStaticTrigger(trigger)
          ? readStatic(wanted, trigger, key)
          : wanted.surface === "jarvis" && trigger === "@"
            ? jarvisMentions(wanted, query, controller.signal)
            : fetchTypeahead(
                { surface: wanted.surface, provider: wanted.provider, cwd: wanted.cwd, trigger, q: query },
                controller.signal,
              ).then((res) => res.items);
        request
          .then((rows) => {
            if (controller.signal.aborted) return;
            setRawItems(rows);
            setLoading(false);
          })
          .catch(() => {
            // An aborted request is the caller's doing; anything else leaves
            // the list empty — the box still works, only the list is gone.
            if (controller.signal.aborted) return;
            setRawItems([]);
            setLoading(false);
          });
      },
      isStaticTrigger(trigger) ? 0 : MENTION_DEBOUNCE_MS,
    );
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [trigger, query, seatKey, readStatic]);

  // A draft that already opens with a command (restored after a thread
  // switch, dictated, pasted) reads the list too, so the command is known
  // without the caret ever sitting in it.
  const opensWithSlash = seat.triggers.includes("/") && /^\s*\/\S/.test(value);
  const namesSkill = seat.triggers.includes("$") && /(^|\s)\$\S/.test(value);
  // While a needed list is still missing, every change of the text asks
  // again: a first read can fail (the CLI starting up) and must not leave the
  // command uncoloured for good.
  const missing = (opensWithSlash && !staticLists[`/|${seatKey}`]) || (namesSkill && !staticLists[`$|${seatKey}`]);
  const retryOn = missing ? value : null;
  useEffect(() => {
    const wanted = seatRef.current;
    for (const [needed, staticTrigger] of [[opensWithSlash, "/"], [namesSkill, "$"]] as const) {
      if (!needed) continue;
      readStatic(wanted, staticTrigger, `${staticTrigger}|${seatKey}`).catch(() => undefined);
    }
  }, [opensWithSlash, namesSkill, seatKey, readStatic, retryOn]);

  const slashList = staticLists[`/|${seatKey}`];
  const skillList = staticLists[`$|${seatKey}`];
  const known = useMemo(
    () => ({ slash: tokenNames(slashList ?? []), skills: tokenNames(skillList ?? []) }),
    [slashList, skillList],
  );
  const triggers = seat.triggers;
  const tokenSpans = useCallback(
    (text: string) => knownTokenSpans(text, triggers, known),
    [triggers, known],
  );

  const items = useMemo(
    () => (trigger && isStaticTrigger(trigger) ? filterItems(rawItems, query) : rawItems),
    [trigger, rawItems, query],
  );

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
    [token, textareaRef, fieldRef, value, setValue, refresh],
  );

  const open = Boolean(token) && (loading || items.length > 0 || query.length > 0);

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
    loading,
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
