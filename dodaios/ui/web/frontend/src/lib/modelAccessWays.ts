/**
 * `/api/society/model-access`: per provider that can be paid two ways (Claude:
 * API key or the plan through Claude Code), the ways that work right now.
 */
import { useQuery } from "@tanstack/react-query";

export async function fetchAccessWays(): Promise<Record<string, string[]>> {
  const res = await fetch("/api/society/model-access");
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const body = (await res.json()) as { access?: Record<string, string[]> };
  return body.access ?? {};
}

export function useAccessWays() {
  return useQuery({ queryKey: ["society", "model-access"], queryFn: fetchAccessWays, staleTime: 60_000 });
}
