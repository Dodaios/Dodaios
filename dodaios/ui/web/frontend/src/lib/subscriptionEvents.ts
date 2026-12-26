/**
 * Leaf event names and query keys shared between startup (`main.tsx`,
 * `agentChatPeers.ts`) and lazy provider/settings modules. Keeping these in a
 * zero-dependency module prevents Rollup from hoisting `providerFamilies.ts`
 * and `agentProviderPrefs.ts` into the entry chunk.
 */

/** A subscription was signed in or out: every list of usable models reloads. */
export const SUBSCRIPTION_CHANGED = "jarvis:subscription-changed";

/** React Query key for `/api/society/provider-prefs`. */
export const AGENT_PROVIDER_PREFS_KEY = ["agent-provider-prefs"] as const;
