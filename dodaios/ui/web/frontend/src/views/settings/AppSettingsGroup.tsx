import { useState } from "react";
import { LookPickerRow } from "@/views/settings/LookPickerRow";
import { OrbOnlyCallRow, SpeakCallsRow } from "@/views/settings/CallBehaviorRows";
import { HtmlLinkRow } from "@/views/settings/HtmlLinkRow";
import { ThreadColumnsRow } from "@/views/settings/ThreadColumnsRow";
import { AppWindow, ExternalLink, MessageCircleQuestion, Monitor, Moon, Sun, Zap } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { useAutostart } from "@/hooks/useAutostart";
import { useKeepAwake } from "@/hooks/useKeepAwake";
import { useTheme, type ThemePreference } from "@/hooks/useTheme";
import { useEventStore } from "@/store/events";
import {
  canOpenLinksInApp,
  useLinkChoiceStore,
  type LinkOpening,
} from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { useT } from "@/i18n";
import {
  SettingsCard,
  SettingsNote,
  SettingsRow,
  SettingsSection,
  SettingsSegmented,
} from "@/views/settings/SettingsLayout";

/**
 * "App settings" group inside the Settings view. Keeps only the two essential
 * app-level controls — colour theme and login autostart — while background
 * services, visual look, and tour replay run with system defaults.
 */
export function AppSettingsGroup() {
  const t = useT();

  return (
    <SettingsSection title={t("settings_view.app_settings_group_title")}>
      <SettingsCard>
        <AppearanceRow />
        <LookPickerRow />
        <OrbOnlyCallRow />
        <SpeakCallsRow />
        <HtmlLinkRow />
        <ThreadColumnsRow />
        <AutostartRow />
        <KeepAwakeRow />
        {canOpenLinksInApp() && <LinksRow />}
      </SettingsCard>
    </SettingsSection>
  );
}

const THEME_OPTIONS: ReadonlyArray<{
  value: ThemePreference;
  icon: typeof Sun;
  labelKey: string;
}> = [
  { value: "dark", icon: Moon, labelKey: "settings_view.appearance.dark" },
  { value: "light", icon: Sun, labelKey: "settings_view.appearance.light" },
  { value: "system", icon: Monitor, labelKey: "settings_view.appearance.system" },
];

/**
 * Colour theme picker — three exclusive choices rather than a dark/light switch,
 * because "follow the system" is a third state a toggle cannot express.
 *
 * The repaint is instant and local (ThemeProvider writes the class on <html>);
 * the PUT that persists it to ``[ui] theme`` runs in the background. So the
 * control never feels like it is waiting on the network, and a failed write
 * costs the user only the persistence, not the switch.
 */
function AppearanceRow() {
  const t = useT();
  const { preference, theme, setPreference } = useTheme();

  return (
    <SettingsRow
      title={t("settings_view.appearance.title")}
      description={
        preference === "system"
          ? `${t("settings_view.appearance.description")} ${t(
              theme === "dark"
                ? "settings_view.appearance.system_now_dark"
                : "settings_view.appearance.system_now_light",
            )}`
          : t("settings_view.appearance.description")
      }
      control={
        <SettingsSegmented
          value={preference}
          onChange={setPreference}
          ariaLabel={t("settings_view.appearance.title")}
          options={THEME_OPTIONS.map(({ value, icon: Icon, labelKey }) => ({
            value,
            label: t(labelKey),
            icon: <Icon aria-hidden />,
          }))}
        />
      }
    />
  );
}

const LINK_OPTIONS: ReadonlyArray<{ value: LinkOpening; icon: typeof Sun; labelKey: string }> = [
  { value: "ask", icon: MessageCircleQuestion, labelKey: "settings_view.links.ask" },
  { value: "app", icon: AppWindow, labelKey: "settings_view.links.app" },
  { value: "browser", icon: ExternalLink, labelKey: "settings_view.links.browser" },
];

/** Where a clicked web link opens; "Ask" brings back the choice a link click offers. */
function LinksRow() {
  const t = useT();
  const preference = useLinkChoiceStore((state) => state.preference);
  const setPreference = useLinkChoiceStore((state) => state.setPreference);
  return (
    <SettingsRow
      title={t("settings_view.links.title")}
      description={t("settings_view.links.description")}
      control={
        <SettingsSegmented
          value={preference}
          onChange={setPreference}
          ariaLabel={t("settings_view.links.title")}
          options={LINK_OPTIONS.map(({ value, icon: Icon, labelKey }) => ({
            value,
            label: t(labelKey),
            icon: <Icon aria-hidden />,
          }))}
        />
      }
    />
  );
}

/**
 * Label + description on the left, a toggle on the right (grouped-card layout). The
 * switch reflects the backend's authoritative ``enabled`` once GET resolves and
 * is disabled while loading/saving or on an unsupported host.
 */
function AutostartRow() {
  const t = useT();
  const { config, loading, error, setEnabled } = useAutostart();
  const pushToast = useEventStore((s) => s.pushToast);
  const [saving, setSaving] = useState(false);

  const supported = config?.supported ?? true;
  const enabled = config?.enabled ?? false;
  // Windows-only: the throttled .lnk fallback is active and can be upgraded to a
  // logon scheduled task (instant start) via a one-time permission prompt.
  const canUpgradeInstantStart =
    supported &&
    enabled &&
    config?.platform === "win32" &&
    config?.mechanism === "shortcut";
  const instantStartActive =
    config?.platform === "win32" && config?.mechanism === "scheduled_task";

  async function onToggle(next: boolean) {
    setSaving(true);
    try {
      const res = await setEnabled(next);
      if (next && res.supported && res.applied_live) {
        pushToast("success", t("settings_view.autostart.enabled_toast"));
      } else if (next && !res.supported) {
        pushToast("warning", res.detail || t("settings_view.autostart.unsupported"));
      } else if (!next) {
        pushToast("success", t("settings_view.autostart.disabled_toast"));
      }
    } catch (e) {
      pushToast("error", (e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  // Re-apply with enabled=true → on Windows this registers the scheduled task via
  // a one-time UAC prompt and drops the fallback shortcut.
  async function onEnableInstantStart() {
    setSaving(true);
    try {
      const res = await setEnabled(true);
      if (res.mechanism === "scheduled_task") {
        pushToast("success", t("settings_view.autostart.instant_start_enabled_toast"));
      } else {
        pushToast("warning", t("settings_view.autostart.instant_start_declined_toast"));
      }
    } catch (e) {
      pushToast("error", (e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const hasDetails = Boolean(
    error ||
      (!supported && !loading) ||
      instantStartActive ||
      canUpgradeInstantStart ||
      (supported && config?.entry_path),
  );

  return (
    <SettingsRow
      title={t("settings_view.autostart.title")}
      description={t("settings_view.autostart.description")}
      control={
        <Switch
          checked={enabled}
          disabled={loading || saving || !supported}
          aria-label={t("settings_view.autostart.title")}
          onCheckedChange={onToggle}
        />
      }
    >
      {hasDetails && (
        <>
          {error && <p className="text-sm text-destructive">{error}</p>}

          {!supported && !loading && (
            <p className="text-sm text-foreground">
              {config?.detail || t("settings_view.autostart.unsupported")}
            </p>
          )}

          {instantStartActive && (
            <p className="text-sm text-muted-foreground">
              {t("settings_view.autostart.instant_start_active")}
            </p>
          )}

          {canUpgradeInstantStart && (
            <SettingsNote className="flex flex-wrap items-center justify-between gap-3">
              <span className="min-w-0 flex-1 text-muted-foreground">
                {t("settings_view.autostart.instant_start_hint")}
              </span>
              <Button size="sm" disabled={saving} onClick={onEnableInstantStart}>
                <Zap aria-hidden />
                {t("settings_view.autostart.enable_instant_start")}
              </Button>
            </SettingsNote>
          )}

          {supported && config?.entry_path && (
            <p className="break-all font-mono text-xs text-muted-foreground">
              {config.entry_path}
            </p>
          )}
        </>
      )}
    </SettingsRow>
  );
}

/**
 * Prevent the host computer from sleeping while at least one coding-agent turn
 * is actively running. Persists to ``[agentic_ide] keep_awake`` and applies live.
 */
function KeepAwakeRow() {
  const t = useT();
  const { status, loading, error, setEnabled } = useKeepAwake();
  const pushToast = useEventStore((s) => s.pushToast);
  const [saving, setSaving] = useState(false);

  const supported = status?.supported ?? true;
  const enabled = status?.enabled ?? false;

  async function onToggle(next: boolean) {
    setSaving(true);
    try {
      const res = await setEnabled(next);
      if (next && res.supported) {
        pushToast("success", t("settings_view.keep_awake.enabled_toast"));
      } else if (next && !res.supported) {
        pushToast("warning", t("settings_view.keep_awake.unsupported"));
      } else {
        pushToast("success", t("settings_view.keep_awake.disabled_toast"));
      }
    } catch (e) {
      pushToast("error", (e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <SettingsRow
      title={t("settings_view.keep_awake.title")}
      description={t("settings_view.keep_awake.description")}
      control={
        <Switch
          checked={enabled}
          disabled={loading || saving || !supported}
          aria-label={t("settings_view.keep_awake.title")}
          onCheckedChange={onToggle}
        />
      }
    >
      {error && <p className="text-sm text-destructive">{error}</p>}
      {!supported && !loading && (
        <p className="text-sm text-foreground">{t("settings_view.keep_awake.unsupported")}</p>
      )}
    </SettingsRow>
  );
}
