/**
 * Readers for the Folio answers: each takes what the backend sent and returns the value
 * it should be, or an empty one, so an answer that is older or younger than this page
 * never takes the page down.
 */

export function list<T>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : [];
}

export function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

export function count(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

export function fields(raw: unknown): Record<string, unknown> {
  return raw && typeof raw === "object" && !Array.isArray(raw) ? (raw as Record<string, unknown>) : {};
}

export function texts(raw: unknown): string[] {
  return list<unknown>(raw)
    .map((item) => text(item))
    .filter(Boolean);
}
