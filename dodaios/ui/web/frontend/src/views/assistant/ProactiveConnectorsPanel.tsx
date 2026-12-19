/**
 * Proactive connector intelligence settings inside the Assistant page's
 * Initiative chapter: scheduled connector scans (level, topics, cadence),
 * daily Morning Brief toggle + local time, manual "Check connectors now"
 * scan, and unmuting muted insight categories.
 *
 * Follows the Assistant page's hairline + `SpecRow` document grammar with
 * zero boxy cards, and hides gracefully whenever the society runtime is
 * unavailable.
 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";

import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useEventStore } from "@/store/events";
import { SpecRow, TextAction } from "@/views/assistant/Section";

export type ProactiveLevel = "off" | "important" | "everything";
export type ProactiveTopic = "mail" | "calendar" | "agents" | "deadlines";
export type ProactiveInterval = 1 | 3 | 6;

export interface ProactiveSettingsPayload {
  level: ProactiveLevel;
  topics: ProactiveTopic[];
  interval_hours: ProactiveInterval;
  timezone: string;
}

export interface ProactiveChecksState {
  available: boolean;
  settings: {
    level: ProactiveLevel;
    topics: ProactiveTopic[];
    interval_hours: ProactiveInterval;
    from_hour?: number;
    to_hour?: number;
    timezone?: string;
  };
  checks?: {
    enabled: boolean;
    runs_per_day?: number;
  };
}

export interface MorningBriefState {
  available: boolean;
  enabled: boolean;
  time: string;
  timezone?: string;
  task_id?: string;
}

export interface LeadInsightsState {
  available?: boolean;
  muted_categories?: string[];
  muted?: string[];
}

const LEVELS: readonly ProactiveLevel[] = ["off", "important", "everything"];
const TOPICS: readonly ProactiveTopic[] = ["mail", "calendar", "agents", "deadlines"];
const INTERVALS: readonly ProactiveInterval[] = [1, 3, 6];
const TIME_RE = /^([01]\d|2[0-3]):[0-5]\d$/;

const PROACTIVE_KEY = ["lead-proactive"] as const;
const BRIEF_KEY = ["lead-brief"] as const;
const INSIGHTS_KEY = ["lead-insights"] as const;

const PILL_BASE =
  "rounded-full border px-3 py-1 text-xs transition-colors " +
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60";
const PILL_ACTIVE = "border-foreground-strong bg-secondary font-medium text-foreground-strong";
const PILL_IDLE = "border-border bg-transparent text-muted-foreground hover:bg-secondary/50 hover:text-foreground";

function browserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  const body: unknown = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = body && typeof body === "object" ? (body as { detail?: unknown }).detail : undefined;
    throw new Error(typeof detail === "string" && detail ? detail : `HTTP ${res.status}`);
  }
  return body as T;
}

function scanCount(body: Record<string, unknown>): number {
  for (const key of ["posted", "delivered", "found", "count"] as const) {
    if (typeof body[key] === "number" && Number.isFinite(body[key])) return body[key] as number;
  }
  if (Array.isArray(body.insights)) return body.insights.length;
  return 0;
}

function mutedList(data: LeadInsightsState | undefined): string[] {
  const raw = Array.isArray(data?.muted_categories)
    ? data.muted_categories
    : Array.isArray(data?.muted)
      ? data.muted
      : [];
  return raw.filter((item): item is string => typeof item === "string" && item.trim().length > 0);
}

function categoryLabel(category: string, t: (key: string) => string): string {
  if ((TOPICS as readonly string[]).includes(category)) {
    return t(`assistant_view.proactive_topic_${category}`);
  }
  return category.replace(/_/g, " ");
}

export function ProactiveConnectorsPanel() {
  const t = useT();
  const client = useQueryClient();
  const pushToast = useEventStore((s) => s.pushToast);
  const [timeDraft, setTimeDraft] = useState<string | null>(null);

  const proactive = useQuery<ProactiveChecksState, Error>({
    queryKey: PROACTIVE_KEY,
    queryFn: () => requestJson<ProactiveChecksState>("/api/agent-chat/lead/proactive"),
    retry: false,
  });

  const brief = useQuery<MorningBriefState, Error>({
    queryKey: BRIEF_KEY,
    queryFn: () => requestJson<MorningBriefState>("/api/agent-chat/lead/brief"),
    retry: false,
    enabled: proactive.data?.available === true,
  });

  const insights = useQuery<LeadInsightsState, Error>({
    queryKey: INSIGHTS_KEY,
    queryFn: () => requestJson<LeadInsightsState>("/api/agent-chat/lead/insights"),
    retry: false,
    enabled: proactive.data?.available === true,
  });

  const saveProactive = useMutation<ProactiveChecksState, Error, ProactiveSettingsPayload>({
    mutationFn: (payload) =>
      requestJson<ProactiveChecksState>("/api/agent-chat/lead/proactive", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }),
    onSuccess: (updated) => {
      if (updated && typeof updated === "object" && "settings" in updated) {
        client.setQueryData(PROACTIVE_KEY, updated);
      } else {
        void client.invalidateQueries({ queryKey: PROACTIVE_KEY });
      }
    },
    onError: (err) => pushToast("error", err.message),
  });

  const saveBrief = useMutation<MorningBriefState, Error, { enabled: boolean; time: string; timezone: string }>({
    mutationFn: (payload) =>
      requestJson<MorningBriefState>("/api/agent-chat/lead/brief", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }),
    onSuccess: (updated) => {
      setTimeDraft(null);
      if (updated && typeof updated === "object" && "enabled" in updated) {
        client.setQueryData(BRIEF_KEY, updated);
      } else {
        void client.invalidateQueries({ queryKey: BRIEF_KEY });
      }
    },
    onError: (err) => pushToast("error", err.message),
  });

  const scanNow = useMutation<Record<string, unknown>, Error, void>({
    mutationFn: () =>
      requestJson<Record<string, unknown>>("/api/agent-chat/lead/proactive/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ force: true }),
      }),
    onSuccess: (body) => {
      const count = scanCount(body);
      const message =
        count === 0
          ? t("assistant_view.proactive_scan_none")
          : count === 1
            ? t("assistant_view.proactive_scan_one")
            : fill(t("assistant_view.proactive_scan_many"), { count: String(count) });
      pushToast("info", message);
      void client.invalidateQueries({ queryKey: INSIGHTS_KEY });
    },
    onError: (err) => pushToast("error", err.message || t("assistant_view.proactive_scan_failed")),
  });

  const unmute = useMutation<unknown, Error, string>({
    mutationFn: (category) =>
      requestJson(`/api/agent-chat/lead/insights/categories/${encodeURIComponent(category)}/unmute`, {
        method: "POST",
      }),
    onSuccess: (_res, category) => {
      client.setQueryData<LeadInsightsState>(INSIGHTS_KEY, (prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          muted_categories: mutedList(prev).filter((entry) => entry !== category),
        };
      });
      pushToast("info", fill(t("assistant_view.proactive_category_unmuted"), { category: categoryLabel(category, t) }));
      void client.invalidateQueries({ queryKey: INSIGHTS_KEY });
    },
    onError: (err) => pushToast("error", err.message),
  });

  if (!proactive.data?.available) return null;

  const settings = proactive.data.settings;
  const level = settings.level ?? "off";
  const topics = Array.isArray(settings.topics) ? settings.topics : [...TOPICS];
  const intervalHours: ProactiveInterval =
    settings.interval_hours === 1 || settings.interval_hours === 6 ? settings.interval_hours : 3;

  const updateProactive = (patch: Partial<Omit<ProactiveSettingsPayload, "timezone">>) => {
    saveProactive.mutate({
      level: patch.level ?? level,
      topics: patch.topics ?? topics,
      interval_hours: patch.interval_hours ?? intervalHours,
      timezone: browserTimezone(),
    });
  };

  const toggleTopic = (topic: ProactiveTopic) => {
    const has = topics.includes(topic);
    const next = TOPICS.filter((item) => (item === topic ? !has : topics.includes(item)));
    updateProactive({ topics: next });
  };

  const briefAvailable = brief.data?.available === true;
  const briefEnabled = brief.data?.enabled === true;
  const briefTime = timeDraft ?? (brief.data?.time || "08:00");
  const muted = mutedList(insights.data);

  const toggleBrief = () => {
    const validTime = TIME_RE.test(briefTime) ? briefTime : "08:00";
    saveBrief.mutate({ enabled: !briefEnabled, time: validTime, timezone: browserTimezone() });
  };

  const changeBriefTime = (nextTime: string) => {
    setTimeDraft(nextTime);
    if (briefEnabled && TIME_RE.test(nextTime)) {
      saveBrief.mutate({ enabled: true, time: nextTime, timezone: browserTimezone() });
    }
  };

  return (
    <div className="mt-4 divide-y divide-border border-t border-border" data-testid="proactive-connectors-panel">
      <SpecRow label={t("assistant_view.proactive_checks_label")}>
        <p className="text-sm leading-6 text-muted-foreground">{t("assistant_view.proactive_checks_hint")}</p>
        <div
          role="group"
          aria-label={t("assistant_view.proactive_checks_label")}
          className="mt-2.5 flex flex-wrap items-center gap-1.5"
        >
          {LEVELS.map((option) => {
            const active = level === option;
            return (
              <button
                key={option}
                type="button"
                aria-pressed={active}
                disabled={saveProactive.isPending}
                data-testid={`proactive-level-${option}`}
                onClick={() => {
                  if (!active) updateProactive({ level: option });
                }}
                className={cn(PILL_BASE, active ? PILL_ACTIVE : PILL_IDLE)}
              >
                {t(`assistant_view.proactive_level_${option}`)}
              </button>
            );
          })}
          <button
            type="button"
            disabled={scanNow.isPending}
            data-testid="proactive-scan-now"
            onClick={() => scanNow.mutate()}
            className={cn(
              "ml-1 inline-flex items-center gap-1.5 rounded-full border border-border bg-card px-3 py-1 text-xs font-medium text-foreground shadow-rim transition-colors",
              "hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60",
            )}
          >
            <RefreshCw aria-hidden className={cn("h-3 w-3 shrink-0", scanNow.isPending && "animate-spin")} />
            <span>{scanNow.isPending ? t("assistant_view.proactive_scanning") : t("assistant_view.proactive_scan_now")}</span>
          </button>
        </div>
      </SpecRow>

      {level !== "off" && (
        <SpecRow label={t("assistant_view.proactive_topics_label")}>
          <div
            role="group"
            aria-label={t("assistant_view.proactive_topics_label")}
            className="flex flex-wrap gap-1.5"
          >
            {TOPICS.map((topic) => {
              const active = topics.includes(topic);
              return (
                <button
                  key={topic}
                  type="button"
                  aria-pressed={active}
                  disabled={saveProactive.isPending}
                  data-testid={`proactive-topic-${topic}`}
                  onClick={() => toggleTopic(topic)}
                  className={cn(PILL_BASE, active ? PILL_ACTIVE : PILL_IDLE)}
                >
                  {t(`assistant_view.proactive_topic_${topic}`)}
                </button>
              );
            })}
          </div>
        </SpecRow>
      )}

      {level !== "off" && (
        <SpecRow label={t("assistant_view.proactive_cadence_label")}>
          <div
            role="group"
            aria-label={t("assistant_view.proactive_cadence_label")}
            className="flex flex-wrap gap-1.5"
          >
            {INTERVALS.map((hours) => {
              const active = intervalHours === hours;
              return (
                <button
                  key={hours}
                  type="button"
                  aria-pressed={active}
                  disabled={saveProactive.isPending}
                  data-testid={`proactive-cadence-${hours}h`}
                  onClick={() => {
                    if (!active) updateProactive({ interval_hours: hours });
                  }}
                  className={cn(PILL_BASE, active ? PILL_ACTIVE : PILL_IDLE)}
                >
                  {t(`assistant_view.proactive_cadence_${hours}h`)}
                </button>
              );
            })}
          </div>
        </SpecRow>
      )}

      {briefAvailable && (
        <SpecRow label={t("assistant_view.proactive_brief_label")}>
          <p className="text-sm leading-6 text-muted-foreground">{t("assistant_view.proactive_brief_hint")}</p>
          <div className="mt-2.5 flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              role="switch"
              aria-checked={briefEnabled}
              disabled={saveBrief.isPending}
              data-testid="proactive-brief-toggle"
              onClick={toggleBrief}
              className={cn(PILL_BASE, briefEnabled ? PILL_ACTIVE : PILL_IDLE)}
            >
              {t(briefEnabled ? "assistant_view.proactive_brief_on" : "assistant_view.proactive_brief_off")}
            </button>
            <input
              type="time"
              value={briefTime}
              disabled={saveBrief.isPending}
              aria-label={t("assistant_view.proactive_brief_time_label")}
              data-testid="proactive-brief-time"
              onChange={(event) => changeBriefTime(event.target.value)}
              className="rounded-md border border-border bg-card px-2 py-1 text-xs text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
            />
          </div>
        </SpecRow>
      )}

      {muted.length > 0 && (
        <SpecRow label={t("assistant_view.proactive_muted_label")}>
          <ul className="flex flex-col gap-1.5" data-testid="proactive-muted-list">
            {muted.map((category) => {
              const label = categoryLabel(category, t);
              return (
                <li key={category} className="flex items-center justify-between gap-4 text-sm">
                  <span className="min-w-0 truncate text-foreground">{label}</span>
                  <TextAction
                    disabled={unmute.isPending}
                    data-testid={`proactive-unmute-${category}`}
                    aria-label={fill(t("assistant_view.proactive_unmute_aria"), { category: label })}
                    onClick={() => unmute.mutate(category)}
                  >
                    {t("assistant_view.proactive_unmute")}
                  </TextAction>
                </li>
              );
            })}
          </ul>
        </SpecRow>
      )}
    </div>
  );
}
