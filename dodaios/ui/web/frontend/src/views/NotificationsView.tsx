import { useEffect, useState } from "react";
import { Bell, Loader2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { useT } from "@/i18n";
import {
  NOTIFY_KINDS,
  PHONE_KINDS,
  getNotifySettings,
  getSlackApprovalState,
  getTelegramState,
  putNotifySettings,
  sendTestNotification,
  type NotifyKind,
  type NotifySettings,
  type NotifySettingsPatch,
  type PhoneKind,
  type TelegramState,
} from "@/lib/remindersApi";
import { cn } from "@/lib/utils";
import {
  SettingsCard,
  SettingsNote,
  SettingsPage,
  SettingsRow,
  SettingsSection,
} from "@/views/settings/SettingsLayout";
import { UrgentCallCard } from "@/views/UrgentCallCard";

const PHONE_LABEL: Record<PhoneKind, string> = {
  decisions: "notify.phone_decisions",
  results: "notify.phone_results",
  failures: "notify.phone_failures",
  progress: "notify.phone_progress",
  brief: "notify.phone_brief",
};

const KIND_LABEL: Record<NotifyKind, string> = {
  reminder: "notify.kind_reminder",
  needs_you: "notify.kind_needs_you",
  approval: "notify.kind_approval",
  finished: "notify.kind_finished",
};

const TIME_INPUT_CLS =
  "h-8 rounded-md border border-border-strong bg-background px-2.5 text-sm tabular-nums text-foreground transition-colors focus-visible:border-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50";

type TestVerdict =
  | { kind: "shown" }
  | { kind: "held"; reason: string }
  | { kind: "unsupported" }
  | null;

/**
 * Settings → Notifications: how the assistant reaches the person while the
 * app is in the background (`dodaios/notify`). Uses the shared SettingsPage
 * reading column and grouped-card rhythm so every toggle aligns cleanly with
 * the rest of Settings and sub-options stay out of the way until enabled.
 */
export function NotificationsView() {
  const t = useT();
  const [settings, setSettings] = useState<NotifySettings | null>(null);
  const [telegram, setTelegram] = useState<TelegramState | null>(null);
  const [slack, setSlack] = useState<TelegramState | null>(null);
  const [saving, setSaving] = useState(false);
  const [errorKey, setErrorKey] = useState<"notify.load_failed" | "notify.save_failed" | null>(null);
  const [testVerdict, setTestVerdict] = useState<TestVerdict>(null);

  useEffect(() => {
    let live = true;
    getNotifySettings().then(
      (body) => { if (live) setSettings(body); },
      () => { if (live) setErrorKey("notify.load_failed"); },
    );
    getTelegramState().then(
      (body) => { if (live) setTelegram(body); },
      () => undefined,
    );
    getSlackApprovalState().then(
      (body) => { if (live) setSlack(body); },
      () => undefined,
    );
    return () => { live = false; };
  }, []);

  const save = async (patch: NotifySettingsPatch) => {
    if (!settings) return;
    setSaving(true);
    setErrorKey(null);
    try {
      setSettings(await putNotifySettings(patch));
    } catch {
      setErrorKey("notify.save_failed");
    } finally {
      setSaving(false);
    }
  };

  const test = async () => {
    setTestVerdict(null);
    try {
      const verdict = await sendTestNotification();
      if (verdict.shown) setTestVerdict({ kind: "shown" });
      else if (verdict.held) setTestVerdict({ kind: "held", reason: verdict.held });
      else setTestVerdict({ kind: "unsupported" });
    } catch {
      setTestVerdict({ kind: "unsupported" });
    }
  };

  const formatHeldReason = (reason: string): string => {
    const map: Record<string, string> = {
      quiet_hours: t("notify.quiet"),
      kind_off: t("notify.kinds"),
      off: t("notify.enabled"),
      looking: t("notify.only_away"),
    };
    return map[reason] ?? reason;
  };

  const testResult =
    testVerdict === null
      ? null
      : testVerdict.kind === "shown"
        ? t("notify.test_shown")
        : testVerdict.kind === "held"
          ? t("notify.test_held").replace("{reason}", formatHeldReason(testVerdict.reason))
          : t("notify.test_unsupported");
  const testTone =
    testVerdict?.kind === "shown"
      ? "success"
      : testVerdict?.kind === "unsupported"
        ? "warning"
        : "default";

  return (
    <div data-testid="notifications-view" className="h-full min-h-0">
      <SettingsPage
        title={t("notify.title")}
        description={t("notify.subtitle")}
        actions={
          <Button variant="outline" size="sm" onClick={() => void test()} data-testid="notify-test">
            <Bell className="h-3.5 w-3.5" aria-hidden />
            {t("notify.test")}
          </Button>
        }
      >
        {(testResult || errorKey) && (
          <div className="space-y-2.5">
            {testResult && (
              <SettingsNote tone={testTone} testId="notify-test-result">
                <p role="status">{testResult}</p>
              </SettingsNote>
            )}
            {errorKey && (
              <SettingsNote tone="error">
                <p role="alert">{t(errorKey)}</p>
              </SettingsNote>
            )}
          </div>
        )}

        {!settings ? (
          <SettingsCard>
            <div className="flex h-36 items-center justify-center" role="status" aria-busy="true">
              <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" aria-hidden />
            </div>
          </SettingsCard>
        ) : (
          <>
            <DesktopSection settings={settings} saving={saving} onSave={save} />
            <ChatApprovalsSection
              settings={settings}
              telegram={telegram}
              slack={slack}
              saving={saving}
              onSave={save}
            />
            <PhoneUpdatesSection settings={settings} saving={saving} onSave={save} />
            {settings.urgent_call && (
              <UrgentCallCard value={settings.urgent_call} saving={saving} onSave={save} />
            )}
          </>
        )}
      </SettingsPage>
    </div>
  );
}

function DesktopSection({
  settings,
  saving,
  onSave,
}: {
  settings: NotifySettings;
  saving: boolean;
  onSave: (patch: NotifySettingsPatch) => Promise<void>;
}) {
  const t = useT();
  const off = !settings.enabled;

  return (
    <section>
      <SettingsCard className="overflow-hidden">
        <SettingsRow
          title={t("notify.enabled")}
          description={t("notify.enabled_hint")}
          control={
            <Switch
              checked={settings.enabled}
              disabled={saving}
              aria-label={t("notify.enabled")}
              data-testid="notify-enabled"
              onCheckedChange={(enabled) => void onSave({ enabled })}
            />
          }
        />

        {!off && (
          <div>
            <div className="bg-secondary/40 px-4 py-2 text-xs font-medium text-muted-foreground">
              {t("notify.kinds_title")}
            </div>
            <ul className="divide-y divide-border/70">
              {NOTIFY_KINDS.map((kind) => (
                <li key={kind} className="flex items-center justify-between gap-6 px-4 py-3">
                  <span className="text-sm text-foreground">{t(KIND_LABEL[kind])}</span>
                  <Switch
                    checked={settings.kinds[kind] !== false}
                    disabled={saving}
                    aria-label={t(KIND_LABEL[kind])}
                    data-testid={`notify-kind-${kind}`}
                    onCheckedChange={(on) => void onSave({ kinds: { [kind]: on } })}
                  />
                </li>
              ))}
            </ul>
          </div>
        )}

        <SettingsRow
          title={t("notify.quiet_title")}
          description={t("notify.quiet_hint")}
          className={cn(off && "opacity-60")}
          control={
            <Switch
              checked={settings.quiet_hours.enabled}
              disabled={saving || off}
              aria-label={t("notify.quiet_title")}
              data-testid="notify-quiet"
              onCheckedChange={(enabled) => void onSave({ quiet_hours: { enabled } })}
            />
          }
        >
          {settings.quiet_hours.enabled && !off && (
            <div className="flex flex-wrap items-center gap-3 pt-1 text-sm">
              <label className="flex items-center gap-2 text-muted-foreground">
                <span>{t("notify.quiet_from")}</span>
                <input
                  type="time"
                  value={settings.quiet_hours.start}
                  disabled={saving}
                  data-testid="notify-quiet-start"
                  onChange={(event) => void onSave({ quiet_hours: { start: event.target.value } })}
                  className={TIME_INPUT_CLS}
                />
              </label>
              <span aria-hidden className="text-muted-foreground">–</span>
              <label className="flex items-center gap-2 text-muted-foreground">
                <span>{t("notify.quiet_to")}</span>
                <input
                  type="time"
                  value={settings.quiet_hours.end}
                  disabled={saving}
                  data-testid="notify-quiet-end"
                  onChange={(event) => void onSave({ quiet_hours: { end: event.target.value } })}
                  className={TIME_INPUT_CLS}
                />
              </label>
            </div>
          )}
        </SettingsRow>
      </SettingsCard>
    </section>
  );
}

function ChatApprovalsSection({
  settings,
  telegram,
  slack,
  saving,
  onSave,
}: {
  settings: NotifySettings;
  telegram: TelegramState | null;
  slack: TelegramState | null;
  saving: boolean;
  onSave: (patch: NotifySettingsPatch) => Promise<void>;
}) {
  const t = useT();

  return (
    <SettingsSection title={t("notify.channels_title")}>
      <SettingsCard>
        <SettingsRow
          title={<ChannelTitle label={t("notify.telegram_title")} state={telegram} />}
          description={
            telegram && !telegram.connected
              ? t("notify.telegram_not_connected")
              : t("notify.telegram_hint")
          }
          control={
            <Switch
              checked={settings.telegram_approvals}
              disabled={saving}
              aria-label={t("notify.telegram_title")}
              data-testid="notify-telegram"
              onCheckedChange={(on) => void onSave({ telegram_approvals: on })}
            />
          }
        />
        <SettingsRow
          title={<ChannelTitle label={t("notify.slack_title")} state={slack} />}
          description={
            slack && !slack.connected
              ? t("notify.slack_not_connected")
              : t("notify.slack_hint")
          }
          control={
            <Switch
              checked={settings.slack_approvals !== false}
              disabled={saving}
              aria-label={t("notify.slack_title")}
              data-testid="notify-slack"
              onCheckedChange={(on) => void onSave({ slack_approvals: on })}
            />
          }
        />
      </SettingsCard>
    </SettingsSection>
  );
}

function ChannelTitle({ label, state }: { label: string; state: TelegramState | null }) {
  return (
    <span className="inline-flex items-center gap-2">
      <span>{label}</span>
      {state && (
        <span
          aria-hidden
          className={cn(
            "h-1.5 w-1.5 shrink-0 rounded-full",
            state.connected ? "bg-success" : "bg-muted-foreground/40",
          )}
        />
      )}
    </span>
  );
}

function PhoneUpdatesSection({
  settings,
  saving,
  onSave,
}: {
  settings: NotifySettings;
  saving: boolean;
  onSave: (patch: NotifySettingsPatch) => Promise<void>;
}) {
  const t = useT();

  return (
    <SettingsSection title={t("notify.phone_title")} description={t("notify.phone_hint")}>
      <SettingsCard>
        <ul className="divide-y divide-border">
          {PHONE_KINDS.map((kind) => (
            <li key={kind} className="flex items-center justify-between gap-6 px-4 py-3">
              <span className="text-sm text-foreground">{t(PHONE_LABEL[kind])}</span>
              <Switch
                checked={settings.phone?.[kind] === true}
                disabled={saving}
                aria-label={t(PHONE_LABEL[kind])}
                data-testid={`notify-phone-${kind}`}
                onCheckedChange={(on) => void onSave({ phone: { [kind]: on } })}
              />
            </li>
          ))}
        </ul>
      </SettingsCard>
    </SettingsSection>
  );
}

export default NotificationsView;
