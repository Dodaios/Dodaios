export function callClock(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  return [Math.floor(total / 60), total % 60].map((n) => String(n).padStart(2, "0")).join(":");
}
