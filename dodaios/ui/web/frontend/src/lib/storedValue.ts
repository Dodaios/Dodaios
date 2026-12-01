import { useSyncExternalStore } from "react";

/**
 * One small value in this browser's storage that every mounted component
 * shares: a change shows at once in each of them, and in the app's other
 * windows. For conveniences such as a rail's order, not for settings: cleared
 * storage just gives the empty value again.
 */
export interface StoredValue<T> {
  read: () => T;
  write: (next: T) => void;
  /** The current value, kept up to date while the component is mounted. */
  use: () => T;
}

/** `parse` turns whatever was stored (`null` when nothing was) into a usable value. */
export function storedValue<T>(key: string, parse: (stored: unknown) => T): StoredValue<T> {
  const listeners = new Set<() => void>();
  // useSyncExternalStore needs the same object for the same stored text.
  let cached: { raw: string | null; value: T } | null = null;

  function read(): T {
    let raw: string | null = null;
    try {
      raw = window.localStorage.getItem(key);
    } catch {
      // Blocked storage reads as nothing stored.
    }
    if (cached && cached.raw === raw) return cached.value;
    let stored: unknown = null;
    try {
      stored = JSON.parse(raw ?? "null");
    } catch {
      // A corrupt value reads as nothing stored.
    }
    cached = { raw, value: parse(stored) };
    return cached.value;
  }

  function write(next: T): void {
    try {
      window.localStorage.setItem(key, JSON.stringify(next));
    } catch {
      // Storage refused the write (private window, quota): keep it for this visit.
      cached = { raw: cached?.raw ?? null, value: next };
    }
    listeners.forEach((listener) => listener());
  }

  function subscribe(listener: () => void): () => void {
    const onStorage = (event: StorageEvent) => {
      if (event.key === key || event.key === null) listener();
    };
    listeners.add(listener);
    window.addEventListener("storage", onStorage);
    return () => {
      listeners.delete(listener);
      window.removeEventListener("storage", onStorage);
    };
  }

  return { read, write, use: () => useSyncExternalStore(subscribe, read, read) };
}

/** A stored list of ids; anything that is not a string is dropped. */
export function idList(stored: unknown): string[] {
  return Array.isArray(stored) ? stored.filter((v): v is string => typeof v === "string") : [];
}
