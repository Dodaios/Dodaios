import { useState } from "react";
import { Check } from "lucide-react";

import { useT } from "@/i18n";
import { openSafeHttpUrl } from "@/lib/openExternal";
import { cn } from "@/lib/utils";
import { isSectionId, useEventStore } from "@/store/events";

import { useAgentChatApi } from "./AgentChatStoreContext";
import { writeComposerDraft } from "./composerDrafts";
import { LeadReply } from "./LeadReply";
import type { NoticeItem } from "./reduce";

/** Notice kind rendered by {@link ProactiveInsightCard}. */
export const PROACTIVE_INSIGHT_KIND = "proactive_insight";

export interface ProactiveInsightOption {
  id: string;
  label: string;
  action: "send_prompt" | "prefill" | "open_section" | "open_url" | string;
  prompt?: string;
  primary?: boolean;
  section?: string;
  url?: string;
}

const SNOOZE_CHOICES: readonly { key: string; minutes: number }[] = [
  { key: "agent_chat.proactive_insight_snooze_1h", minutes: 60 },
  { key: "agent_chat.proactive_insight_snooze_3h", minutes: 180 },
  { key: "agent_chat.proactive_insight_snooze_tomorrow", minutes: 1080 },
];

const SOURCE_LABELS: Readonly<Record<string, string>> = {
  mail: "assistant_view.proactive_topic_mail",
  calendar: "assistant_view.proactive_topic_calendar",
  agents: "assistant_view.proactive_topic_agents",
  deadlines: "assistant_view.proactive_topic_deadlines",
};

const QUIET_LINK =
  "-mx-1 rounded px-1 py-0.5 text-muted-foreground transition-colors hover:text-foreground " +
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60";

const str = (value: unknown): string => (typeof value === "string" ? value : "");

function parseSources(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  return raw.filter((entry): entry is string => typeof entry === "string" && entry.trim().length > 0);
}

function parseOptions(raw: unknown): ProactiveInsightOption[] {
  if (!Array.isArray(raw)) return [];
  const out: ProactiveInsightOption[] = [];
  for (const entry of raw) {
    if (!entry || typeof entry !== "object") continue;
    const rec = entry as Record<string, unknown>;
    const id = str(rec.id).trim();
    const label = str(rec.label).trim();
    const action = str(rec.action).trim();
    if (!id || !label || !action) continue;
    out.push({
      id,
      label,
      action,
      prompt: typeof rec.prompt === "string" ? rec.prompt : undefined,
      primary: rec.primary === true,
      section: typeof rec.section === "string" ? rec.section : undefined,
      url: typeof rec.url === "string" ? rec.url : undefined,
    });
  }
  return out;
}

function focusComposer(): void {
  const fields = [...document.querySelectorAll<HTMLElement>("[data-jarvis-chat-input]")];
  const field = fields.find((node) => node.offsetParent !== null) ?? fields[0];
  if (!field) return;
  field.focus();
  if (!field.isContentEditable) return;
  const selection = window.getSelection();
  if (!selection) return;
  const range = document.createRange();
  range.selectNodeContents(field);
  range.collapse(false);
  selection.removeAllRanges();
  selection.addRange(range);
}

interface FeedbackPayload {
  outcome: "acted" | "snoozed" | "not_useful" | "less_like_this" | "dismissed";
  option_id?: string;
  option_label?: string;
  category?: string;
  topic?: string;
  snooze_minutes?: number;
}

async function postInsightFeedback(insightId: string, body: FeedbackPayload): Promise<boolean> {
  if (!insightId) return true;
  const res = await fetch(`/api/agent-chat/lead/insights/${encodeURIComponent(insightId)}/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return res.ok;
}

async function postInsightUndo(insightId: string): Promise<boolean> {
  if (!insightId) return true;
  const res = await fetch(`/api/agent-chat/lead/insights/${encodeURIComponent(insightId)}/undo`, {
    method: "POST",
  });
  return res.ok;
}

function settledLabel(status: string, t: (key: string) => string): string {
  if (status === "snoozed") return t("agent_chat.proactive_insight_settled_snoozed");
  if (status === "not_useful") return t("agent_chat.proactive_insight_settled_not_useful");
  if (status === "less_like_this") return t("agent_chat.proactive_insight_settled_less_like_this");
  if (status === "dismissed") return t("agent_chat.proactive_insight_settled_dismissed");
  return t("agent_chat.proactive_insight_settled_acted");
}

interface LocalOverride {
  itemKey: string;
  baseRemote: string;
  status: string;
  chosenLabel: string;
}

/**
 * A proactive connector insight spoken by the assistant in its chat, with
 * one-click follow-up option chips and quiet snooze/relevance feedback controls.
 */
export function ProactiveInsightCard({ item }: { item: NoticeItem }) {
  const t = useT();
  const chatStore = useAgentChatApi();
  const [snoozeOpen, setSnoozeOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [override, setOverride] = useState<LocalOverride | null>(null);

  const insightId = str(item.data.insight_id).trim();
  const itemKey = `${item.id}:${insightId}`;
  const category = str(item.data.category).trim();
  const topic = str(item.data.topic).trim();
  const urgency = str(item.data.urgency).trim();
  const words = str(item.data.voice).trim() || str(item.data.text).trim() || item.text.trim();
  const sources = parseSources(item.data.sources);
  const options = parseOptions(item.data.options);

  if (!words) return null;

  const remoteStatus = item.resolved.trim() || str(item.data.feedback).trim();
  const remoteChosenLabel = str(item.data.chosen_option_label).trim();
  const activeOverride =
    override && override.itemKey === itemKey && override.baseRemote === remoteStatus ? override : null;
  const effectiveStatus = activeOverride ? activeOverride.status : remoteStatus;
  const chosenLabel = activeOverride ? activeOverride.chosenLabel : remoteChosenLabel;
  const settled = effectiveStatus.length > 0;
  const canUndo = effectiveStatus === "not_useful" || effectiveStatus === "less_like_this" || effectiveStatus === "dismissed";

  const formattedSources = sources.map((source) => {
    const key = SOURCE_LABELS[source];
    return key ? t(key) : source;
  });

  const sendFeedback = (payload: FeedbackPayload, nextStatus: string, nextChosenLabel: string, rollbackOnFail: boolean) => {
    setSnoozeOpen(false);
    setOverride({ itemKey, baseRemote: remoteStatus, status: nextStatus, chosenLabel: nextChosenLabel });
    if (!insightId) return;
    setBusy(true);
    void postInsightFeedback(insightId, payload)
      .then((ok) => {
        if (!ok && rollbackOnFail) {
          setOverride(null);
          useEventStore.getState().pushToast("error", t("agent_chat.proactive_insight_action_failed"));
        }
      })
      .catch(() => {
        if (rollbackOnFail) {
          setOverride(null);
          useEventStore.getState().pushToast("error", t("agent_chat.proactive_insight_action_failed"));
        }
      })
      .finally(() => setBusy(false));
  };

  const handleOption = (opt: ProactiveInsightOption) => {
    if (opt.action === "send_prompt") {
      const prompt = (opt.prompt ?? "").trim() || opt.label;
      void chatStore.getState().send(prompt);
    } else if (opt.action === "prefill") {
      const text = (opt.prompt ?? "").trim() || opt.label;
      const sessionId = chatStore.getState().activeSessionId;
      writeComposerDraft(chatStore, sessionId, { text, choices: [] });
      window.requestAnimationFrame(() => window.requestAnimationFrame(focusComposer));
    } else if (opt.action === "open_section") {
      if (isSectionId(opt.section)) {
        useEventStore.getState().setActiveSection(opt.section);
      }
    } else if (opt.action === "open_url") {
      openSafeHttpUrl(opt.url);
    }

    sendFeedback(
      {
        outcome: "acted",
        option_id: opt.id,
        option_label: opt.label,
        category,
        topic,
      },
      "acted",
      opt.label,
      false,
    );
  };

  const handleSnooze = (minutes: number) => {
    sendFeedback(
      { outcome: "snoozed", snooze_minutes: minutes, category, topic },
      "snoozed",
      "",
      true,
    );
  };

  const handleFeedback = (outcome: "not_useful" | "less_like_this") => {
    sendFeedback({ outcome, category, topic }, outcome, "", true);
  };

  const handleUndo = () => {
    const previousOverride = activeOverride;
    setOverride({ itemKey, baseRemote: remoteStatus, status: "", chosenLabel: "" });
    if (!insightId) return;
    setBusy(true);
    void postInsightUndo(insightId)
      .then((ok) => {
        if (!ok) {
          setOverride(previousOverride);
          useEventStore.getState().pushToast("error", t("agent_chat.proactive_insight_action_failed"));
        }
      })
      .catch(() => {
        setOverride(previousOverride);
        useEventStore.getState().pushToast("error", t("agent_chat.proactive_insight_action_failed"));
      })
      .finally(() => setBusy(false));
  };

  return (
    <div
      className="lead-turn"
      data-testid="proactive-insight"
      data-insight-id={insightId}
      data-urgency={urgency || undefined}
      data-state={settled ? "settled" : "open"}
      data-message-id={item.id}
    >
      <div className="lead-face-lane" aria-hidden />
      <div className="lead-turn-body">
        {formattedSources.length > 0 ? (
          <p
            data-testid="proactive-insight-sources"
            className="mb-1 ml-3 text-[11px] text-muted-foreground"
          >
            {formattedSources.join(" · ")}
          </p>
        ) : null}
        <LeadReply text={words} live={false} />
        {!settled ? (
          <>
            {options.length > 0 ? (
              <div
                role="group"
                aria-label={t("agent_chat.proactive_insight_options_label")}
                data-testid="proactive-insight-options"
                className="ml-3 mt-1.5 flex flex-wrap gap-1.5"
              >
                {options.map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    disabled={busy}
                    data-testid={`proactive-insight-option-${opt.id}`}
                    onClick={() => handleOption(opt)}
                    className={cn(
                      "rounded-full border bg-card px-3 py-1.5 text-xs text-foreground shadow-rim transition-colors hover:bg-secondary",
                      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60",
                      opt.primary ? "border-accent/40 font-medium" : "border-border",
                    )}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            ) : null}
            <div
              data-testid="proactive-insight-feedback"
              className="ml-3 mt-1 flex flex-wrap items-center gap-3 text-xs text-muted-foreground"
            >
              <button
                type="button"
                disabled={busy}
                aria-expanded={snoozeOpen}
                data-testid="proactive-insight-snooze-toggle"
                onClick={() => setSnoozeOpen((open) => !open)}
                className={QUIET_LINK}
              >
                {t("agent_chat.proactive_insight_snooze")}
              </button>
              <button
                type="button"
                disabled={busy}
                data-testid="proactive-insight-not-useful"
                onClick={() => handleFeedback("not_useful")}
                className={QUIET_LINK}
              >
                {t("agent_chat.proactive_insight_not_useful")}
              </button>
              <button
                type="button"
                disabled={busy}
                data-testid="proactive-insight-less-like-this"
                onClick={() => handleFeedback("less_like_this")}
                className={QUIET_LINK}
              >
                {t("agent_chat.proactive_insight_less_like_this")}
              </button>
            </div>
            {snoozeOpen ? (
              <div
                role="group"
                aria-label={t("agent_chat.proactive_insight_snooze_label")}
                data-testid="proactive-insight-snooze-choices"
                className="ml-3 mt-1.5 flex flex-wrap items-center gap-1.5 text-xs"
              >
                <span className="mr-0.5 text-muted-foreground">
                  {t("agent_chat.proactive_insight_snooze_label")}
                </span>
                {SNOOZE_CHOICES.map((choice) => (
                  <button
                    key={choice.minutes}
                    type="button"
                    disabled={busy}
                    data-testid={`proactive-insight-snooze-${choice.minutes}`}
                    onClick={() => handleSnooze(choice.minutes)}
                    className="rounded-md px-1.5 py-0.5 text-foreground ring-1 ring-inset ring-border transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
                  >
                    {t(choice.key)}
                  </button>
                ))}
              </div>
            ) : null}
          </>
        ) : (
          <div
            data-testid="proactive-insight-settled"
            className="ml-3 mt-1 flex items-center gap-2 text-xs text-muted-foreground"
          >
            {effectiveStatus === "acted" ? (
              <span className="inline-flex items-center gap-1">
                <Check aria-hidden className="h-3 w-3 shrink-0" />
                <span>{chosenLabel || t("agent_chat.proactive_insight_settled_acted")}</span>
              </span>
            ) : (
              <span>{settledLabel(effectiveStatus, t)}</span>
            )}
            {canUndo ? (
              <button
                type="button"
                disabled={busy}
                data-testid="proactive-insight-undo"
                onClick={handleUndo}
                className={QUIET_LINK}
              >
                {t("agent_chat.proactive_insight_undo")}
              </button>
            ) : null}
          </div>
        )}
      </div>
    </div>
  );
}
