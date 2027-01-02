import { useEffect, useState } from "react";

import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { useT } from "@/i18n";
import {
  URGENT_EVENTS,
  type NotifySettingsPatch,
  type UrgentCallSettings,
  type UrgentEvent,
} from "@/lib/remindersApi";
import { cn } from "@/lib/utils";
import {
  SettingsCard,
  SettingsNote,
  SettingsRow,
} from "@/views/settings/SettingsLayout";

const EVENT_LABEL: Record<UrgentEvent, string> = {
  approval: "notify.urgent_event_approval",
  question: "notify.urgent_event_question",
  watchdog: "notify.urgent_event_watchdog",
};

const PHONE_RE = /^\+[1-9]\d{6,14}$/;

type NumberKey = "deadline_min" | "max_per_day" | "escalate_after_min";

/**
 * Settings → Notifications → "Call me for urgent decisions". Off by default;
 * when turned off only the master switch row renders so the page stays calm.
 * Every field saves on its own (numbers and text on blur), and the backend
 * clamps out-of-range values (`dodaios/notify/settings.py`).
 */
export function UrgentCallCard({
  value,
  saving,
  onSave,
}: {
  value: UrgentCallSettings;
  saving: boolean;
  onSave: (patch: NotifySettingsPatch) => Promise<void> | void;
}) {
  const t = useT();
  const [words, setWords] = useState(value.keywords.join(", "));
  const [phone, setPhone] = useState(value.phone_number);
  const [numbers, setNumbers] = useState<Record<NumberKey, string>>({
    deadline_min: String(value.deadline_min),
    max_per_day: String(value.max_per_day),
    escalate_after_min: String(value.escalate_after_min),
  });

  // What the server kept (clamped, trimmed) replaces what was typed.
  useEffect(() => {
    setWords(value.keywords.join(", "));
    setPhone(value.phone_number);
    setNumbers({
      deadline_min: String(value.deadline_min),
      max_per_day: String(value.max_per_day),
      escalate_after_min: String(value.escalate_after_min),
    });
  }, [value]);

  const save = (urgent: NonNullable<NotifySettingsPatch["urgent_call"]>) =>
    void onSave({ urgent_call: urgent });
  const cleanPhone = phone.replace(/\s+/g, "");
  const phoneBad = cleanPhone !== "" && !PHONE_RE.test(cleanPhone);

  const renderNumberRow = (key: NumberKey, label: string, hint?: string) => (
    <SettingsRow
      title={label}
      description={hint}
      control={
        <Input
          type="number"
          min={0}
          inputMode="numeric"
          aria-label={label}
          value={numbers[key]}
          disabled={saving}
          data-testid={`notify-urgent-${key}`}
          className="h-8 w-20 text-right tabular-nums"
          onChange={(event) => setNumbers({ ...numbers, [key]: event.target.value })}
          onBlur={() => {
            const n = Number.parseInt(numbers[key], 10);
            if (Number.isFinite(n) && n !== value[key]) save({ [key]: n });
            else setNumbers({ ...numbers, [key]: String(value[key]) });
          }}
        />
      }
    />
  );

  return (
    <section>
      <SettingsCard className="overflow-hidden">
        <div data-testid="notify-urgent-card" className="divide-y divide-border">
          <SettingsRow
            title={t("notify.urgent_title")}
            description={t("notify.urgent_hint")}
            control={
              <Switch
                checked={value.enabled}
                disabled={saving}
                aria-label={t("notify.urgent_title")}
                data-testid="notify-urgent-enabled"
                onCheckedChange={(enabled) => save({ enabled })}
              />
            }
          />

          {value.enabled && (
            <>
              <div>
                <div className="bg-secondary/40 px-4 py-2 text-xs font-medium text-muted-foreground">
                  {t("notify.urgent_events_title")}
                </div>
                <ul className="divide-y divide-border/70">
                  {URGENT_EVENTS.map((kind) => (
                    <li key={kind} className="flex items-center justify-between gap-6 px-4 py-3">
                      <span className="text-sm text-foreground">{t(EVENT_LABEL[kind])}</span>
                      <Switch
                        checked={value.events[kind] !== false}
                        disabled={saving}
                        aria-label={t(EVENT_LABEL[kind])}
                        data-testid={`notify-urgent-event-${kind}`}
                        onCheckedChange={(on) => save({ events: { [kind]: on } })}
                      />
                    </li>
                  ))}
                </ul>
              </div>

              <SettingsRow
                title={t("notify.urgent_keywords")}
                description={t("notify.urgent_keywords_hint")}
              >
                <Input
                  value={words}
                  disabled={saving}
                  aria-label={t("notify.urgent_keywords")}
                  data-testid="notify-urgent-keywords"
                  className="h-9"
                  onChange={(event) => setWords(event.target.value)}
                  onBlur={() => {
                    const next = words.split(",").map((w) => w.trim()).filter(Boolean);
                    if (next.join("|").toLowerCase() !== value.keywords.join("|")) {
                      save({ keywords: next });
                    }
                  }}
                />
              </SettingsRow>

              {renderNumberRow("deadline_min", t("notify.urgent_deadline"), t("notify.urgent_deadline_hint"))}
              {renderNumberRow("escalate_after_min", t("notify.urgent_escalate"), t("notify.urgent_escalate_hint"))}
              {renderNumberRow("max_per_day", t("notify.urgent_max_per_day"))}

              <SettingsRow
                title={t("notify.urgent_route")}
                control={
                  <div
                    role="group"
                    aria-label={t("notify.urgent_route")}
                    className="inline-flex items-center gap-0.5 rounded-md border border-border p-0.5"
                  >
                    {(["desktop", "phone"] as const).map((route) => {
                      const active = value.route === route;
                      return (
                        <button
                          key={route}
                          type="button"
                          aria-pressed={active}
                          disabled={saving}
                          data-testid={`notify-urgent-route-${route}`}
                          onClick={() => save({ route })}
                          className={cn(
                            "inline-flex h-7 items-center rounded px-2.5 text-sm font-medium transition-colors",
                            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50",
                            active
                              ? "bg-secondary text-foreground-strong"
                              : "text-muted-foreground hover:text-foreground",
                          )}
                        >
                          {t(route === "desktop" ? "notify.urgent_route_desktop" : "notify.urgent_route_phone")}
                        </button>
                      );
                    })}
                  </div>
                }
              />

              {value.route === "phone" && (
                <SettingsRow
                  title={t("notify.urgent_phone")}
                  description={t("notify.urgent_phone_hint")}
                >
                  <Input
                    type="tel"
                    value={phone}
                    placeholder="+4915112345678"
                    aria-label={t("notify.urgent_phone")}
                    aria-invalid={phoneBad}
                    disabled={saving}
                    data-testid="notify-urgent-phone"
                    className="h-9 max-w-xs tabular-nums"
                    onChange={(event) => setPhone(event.target.value)}
                    onBlur={() => {
                      if (!phoneBad && cleanPhone !== value.phone_number) {
                        save({ phone_number: cleanPhone });
                      }
                    }}
                  />
                  {phoneBad && (
                    <SettingsNote tone="error">
                      <p role="alert">{t("notify.urgent_phone_invalid")}</p>
                    </SettingsNote>
                  )}
                </SettingsRow>
              )}
            </>
          )}
        </div>
      </SettingsCard>
    </section>
  );
}
