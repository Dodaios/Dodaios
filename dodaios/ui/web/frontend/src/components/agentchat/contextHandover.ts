import { fill } from "@/i18n";
import type { AgentChatSession, CuratedModel } from "@/lib/agentChatApi";
import type { ProviderOption } from "@/store/agentChat";
import { CONVERSATION_CLEARED, runningTurn, type NoticeItem, type Timeline, type TurnItem } from "./reduce";

/** The thread handed its conversation context over to a fresh session (`context_handover.py`). */
export const CONTEXT_HANDOVER_KIND = "context_handover";

/** Default continuation message sent when clicking "Continue" on a pending handover. */
export const DEFAULT_HANDOVER_CONTINUE_PROMPT =
  "Continue from the handed-over context above. Pick up right where the previous agent left off without repeating completed work.";

export function isContextHandover(item: NoticeItem): boolean {
  return item.kind === CONTEXT_HANDOVER_KIND;
}

const str = (value: unknown): string => (typeof value === "string" ? value : "");
const num = (value: unknown): number => {
  const n = typeof value === "number" ? value : Number(value);
  return Number.isFinite(n) && n > 0 ? Math.round(n) : 0;
};

function formatTokenCount(tokens: number, locale: string): string {
  const fmt = (n: number, digits: number) =>
    new Intl.NumberFormat(locale, { maximumFractionDigits: digits }).format(n);
  if (tokens >= 1_000_000) return `${fmt(tokens / 1_000_000, 1)}M`;
  if (tokens >= 1_000) return `${fmt(tokens / 1_000, tokens < 10_000 ? 1 : 0)}k`;
  return fmt(tokens, 0);
}

/**
 * Localized timeline line for a persisted `context_handover` notice.
 * Falls back to the backend's English sentence when structured fields are absent.
 */
export function contextHandoverText(
  item: NoticeItem,
  t: (key: string) => string,
  locale: string,
): string {
  const base = "thread_turn.context_handover";
  const data = item.data ?? {};
  const from = str(data.from_label) || str(data.from_model) || str(data.from_provider);
  const to = str(data.to_label) || str(data.to_model) || str(data.to_provider);
  const included = num(data.turns_included);
  const total = num(data.turns_total);
  const omitted = num(data.omitted_turns);
  const tokens = num(data.estimated_tokens);

  if (!to) return item.text;

  const reason = str(data.reason);
  let headline: string;
  if (reason === "resume_lost") {
    headline = fill(t(`${base}.resume_lost`), { to });
  } else if (from && from !== to) {
    headline = fill(t(`${base}.switched`), { from, to });
  } else {
    headline = fill(t(`${base}.fresh`), { to });
  }

  const meta: string[] = [];
  if (omitted > 0 && total > 0) {
    meta.push(fill(t(`${base}.turns_partial`), { included, total }));
  } else if (included > 0) {
    meta.push(fill(t(included === 1 ? `${base}.turn_one` : `${base}.turns_many`), { count: included }));
  }
  if (tokens > 0) {
    meta.push(fill(t(`${base}.tokens`), { tokens: formatTokenCount(tokens, locale) }));
  }
  return meta.length ? `${headline} · ${meta.join(" · ")}` : headline;
}

export interface PendingHandover {
  kind: "provider_switch" | "fresh_session";
  fromProvider: string;
  fromModel: string;
  fromLabel: string;
  toProvider: string;
  toModel: string;
  toLabel: string;
  turns: number;
}

function providerDisplay(provider: ProviderOption | undefined, fallbackId: string): string {
  if (!provider) return fallbackId;
  if (provider.agent === "claude") return "Claude Code";
  if (provider.agent === "codex") return "Codex";
  return provider.label || provider.id;
}

/** Human-readable seat label ("Claude Fable 5.2", "Gemini 4 Neon", or agent name). */
export function seatDisplayLabel(
  providerId: string,
  modelId: string,
  providers: readonly ProviderOption[],
  liveModels: Record<string, CuratedModel[]>,
): string {
  const provider = providers.find((row) => row.id === providerId);
  const provName = providerDisplay(provider, providerId);
  const cleanModel = (modelId || "").trim();
  if (!cleanModel) return provName;
  const baseId = cleanModel.replace(/\[1m\]$/i, "");
  const list = [
    ...(liveModels[providerId] ?? []),
    ...(provider?.curated_models ?? []),
  ];
  const found = list.find((m) => m.id === cleanModel || m.id === baseId);
  const modelLabel = found?.label || cleanModel;
  if (!provName) return modelLabel;
  const firstWord = provName.split(/\s+/)[0]?.toLowerCase() ?? "";
  if (firstWord && modelLabel.toLowerCase().includes(firstWord)) return modelLabel;
  if (providerId === "antigravity" && modelLabel.toLowerCase().startsWith("gemini")) return modelLabel;
  return `${provName} · ${modelLabel}`;
}

/**
 * Derive whether an idle coding thread has an armed context handover waiting
 * for the next message (e.g. after switching provider in the composer, handing
 * over into a new thread, or arming a fresh context reset).
 */
export function pendingHandover(
  session: AgentChatSession | null,
  timeline: Timeline,
  providers: readonly ProviderOption[],
  liveModels: Record<string, CuratedModel[]>,
): PendingHandover | null {
  if (!session || session.surface !== "agent") return null;
  if (session.forked_from && !session.cleared_seq) return null;
  if (session.running || runningTurn(timeline) !== null) return null;

  // Ignore anything before the newest `/clear`.
  let start = 0;
  for (let i = timeline.items.length - 1; i >= 0; i--) {
    const item = timeline.items[i];
    if (item.type === "notice" && item.kind === CONVERSATION_CLEARED) {
      start = i + 1;
      break;
    }
  }
  const turns = timeline.items
    .slice(start)
    .filter((item): item is TurnItem => item.type === "turn");
  if (turns.length === 0) return null;

  const lastTurn = turns[turns.length - 1];
  const fromProvider = lastTurn.provider || "";
  const fromModel = lastTurn.model || "";
  const toProvider = session.provider || "";
  const toModel = session.model || "";
  if (!toProvider) return null;

  const targetRow = providers.find((row) => row.id === toProvider);
  const providerChanged = Boolean(fromProvider) && fromProvider !== toProvider;
  const statelessRunner = targetRow?.runner === "dsh-cli" || targetRow?.runner === "api";
  const freshSession = !providerChanged && !session.vendor_session && !statelessRunner;

  if (!providerChanged && !freshSession) return null;

  return {
    kind: providerChanged ? "provider_switch" : "fresh_session",
    fromProvider,
    fromModel,
    fromLabel: seatDisplayLabel(fromProvider, fromModel, providers, liveModels),
    toProvider,
    toModel,
    toLabel: seatDisplayLabel(toProvider, toModel, providers, liveModels),
    turns: turns.length,
  };
}
