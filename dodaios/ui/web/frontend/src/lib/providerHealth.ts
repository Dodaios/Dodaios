/**
 * One provider row's LIVE state, from `GET /api/agent-chat/provider-health`.
 * `status` mirrors dodaios/brain/section_health.py — the same vocabulary the
 * API-Keys tab dots use, so the two screens cannot disagree.
 */
export type ProviderHealthStatus = "ok" | "needs_setup" | "error" | "unknown";

export interface ProviderHealth {
  provider: string;
  status: ProviderHealthStatus;
  /** "bad_key" | "no_credits" | "timeout" | … — turned into a sentence by the UI. */
  reason: string;
  /** The provider's own words, for the tooltip. */
  detail: string;
}
