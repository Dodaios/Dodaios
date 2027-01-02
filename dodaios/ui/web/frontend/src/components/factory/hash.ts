/** A stable number in [0, 1) for a text, e.g. an order's colour from its id. */
export function hashUnit(text: string): number {
  let value = 2166136261;
  for (let index = 0; index < text.length; index += 1) {
    value ^= text.charCodeAt(index);
    value = Math.imul(value, 16777619);
  }
  return ((value >>> 0) % 100_000) / 100_000;
}
