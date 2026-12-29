/**
 * The setup window: one compact centred dialog over the dimmed app.
 *
 * Opens directly on the detected coding CLIs & providers screen (merging the
 * old empty Name splash; the assistant defaults to "Dodaios" and stays editable
 * in Settings) with the top-right language switcher, an immediate primary
 * "Start coding" CTA whenever any CLI/key/Ollama is ready, and optional links
 * for Voice & Wake Word or the 30-second tour.
 */
import { ArrowLeft, ArrowRight, Loader2 } from "lucide-react";
import { lazy, Suspense, useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { useAutostart } from "@/hooks/useAutostart";
import { useKeybinds, validateCombo } from "@/hooks/useHotkey";
import { useWakeWord } from "@/hooks/useWakeWord";
import { fill, setUiLanguage, useT, useUiLanguage, type UiLanguage } from "@/i18n";
import { backendMessage } from "@/lib/backendMessage";
import { cn } from "@/lib/utils";
import { formatCombo, validationText } from "@/views/settings/KeybindRow";
import { useChordCapture } from "@/views/settings/useChordCapture";
import { GuidePetFigure } from "../pet/GuidePet";
import { TOUR_LAYER_ATTR } from "../tourEvents";
import { QuietAction } from "../ui";
import { ConnectStep } from "./ConnectStep";
import type { FirstSeatPick } from "./firstSeat";
import type { WizardStepId } from "./setupSteps";

const OnboardingVoiceProviders = lazy(() => import("@/views/apikeys/VoiceProviderSetup"));

const LANGS: UiLanguage[] = ["en", "de", "es", "zh", "pt"];
// Each language names itself, so a reader finds theirs before they can read
// the rest of the window. Latin-script codes read fine as letters; Chinese
// readers look for the characters.
const LANG_SWITCH_LABEL: Record<UiLanguage, string> = {
  en: "EN",
  de: "DE",
  es: "ES",
  zh: "中文",
  pt: "PT",
};

export function SetupWizard({
  step,
  preview,
  restartRequired,
  onStep,
  onTakeTour,
  onComplete,
  onPick,
  onWakeRestartChange,
}: {
  step: WizardStepId;
  /** A replay from Settings: nothing restarts at the end. */
  preview: boolean;
  /** True when a restart-requiring setting (wake word or UI language) changed. */
  restartRequired: boolean;
  /** Navigate between setup screens (optional Voice, Back to Connect). */
  onStep: (target: WizardStepId) => void;
  /** Start the optional 30-second guided tour. */
  onTakeTour: () => void;
  /** Finish setup directly into the workspace (`connected` = anything ready). */
  onComplete: (connected: boolean) => Promise<void>;
  /** What the person connected during setup; the first chat starts on it. */
  onPick: (pick: FirstSeatPick) => void;
  /** Notify whether wake-word activation changed during this setup session. */
  onWakeRestartChange: (required: boolean) => void;
}) {
  const t = useT();
  const titleId = useId();

  return createPortal(
    <div
      {...{ [TOUR_LAYER_ATTR]: "" }}
      className="fixed inset-0 z-[110] grid place-items-center overflow-y-auto bg-scrim/50 p-4 backdrop-blur-[2px]"
      data-testid="setup-window-backdrop"
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        data-testid="setup-card"
        data-step={step}
        className="relative flex max-h-[calc(100vh-32px)] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-border bg-popover text-popover-foreground shadow-float"
      >
        <header className="shrink-0 px-6 pb-4 pt-5">
          <div className="flex items-center gap-2.5">
            <GuidePetFigure state="success" px={34} />
            <h1 id={titleId} className="text-lg font-semibold tracking-tight text-foreground">
              {t("first_run.window.title")}
            </h1>
            <LanguageSwitch className="ml-auto" />
          </div>
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto border-t border-border bg-background/60 px-6 py-6">
          {step === "connect" && (
            <ConnectStepFrame
              onOpenVoice={() => onStep("voice")}
              onTakeTour={onTakeTour}
              onComplete={onComplete}
              onPick={onPick}
            />
          )}
          {step === "voice" && (
            <VoiceStep
              preview={preview}
              restartRequired={restartRequired}
              onBack={() => onStep("connect")}
              onTakeTour={onTakeTour}
              onFinish={() => void onComplete(true)}
              onWakeRestartChange={onWakeRestartChange}
            />
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}

/* ---------------------------------------------------------------- framing */

function LanguageSwitch({ className }: { className?: string }) {
  const t = useT();
  const lang = useUiLanguage();
  return (
    <div
      className={cn("flex items-center gap-0.5 rounded-full border border-border p-0.5", className)}
      role="radiogroup"
      aria-label={t("first_run.window.language")}
    >
      {LANGS.map((code) => (
        <button
          key={code}
          type="button"
          role="radio"
          aria-checked={lang === code}
          onClick={() => setUiLanguage(code)}
          data-testid={`onboarding-lang-${code}`}
          className={cn(
            "rounded-full px-2.5 py-0.5 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            lang === code ? "bg-secondary font-medium text-foreground" : "text-muted-foreground hover:text-foreground",
          )}
        >
          {LANG_SWITCH_LABEL[code]}
        </button>
      ))}
    </div>
  );
}

function StepHead({ title, lede }: { title: string; lede: string }) {
  return (
    <>
      <h2 className="text-2xl font-semibold tracking-tight text-foreground" data-testid="setup-step-title">
        {title}
      </h2>
      <p className="mt-2 text-sm leading-relaxed text-muted-foreground">{lede}</p>
    </>
  );
}

function StepFooter({ left, children }: { left?: ReactNode; children: ReactNode }) {
  return (
    <div className="mt-6 flex flex-wrap items-center justify-between gap-3">
      <div>{left}</div>
      <div className="flex items-center gap-2">{children}</div>
    </div>
  );
}

function BackAction({ onClick }: { onClick: () => void }) {
  const t = useT();
  return (
    <QuietAction onClick={onClick} className="inline-flex items-center gap-1 text-sm" testId="setup-back">
      <ArrowLeft aria-hidden className="h-3.5 w-3.5" />
      {t("first_run.back")}
    </QuietAction>
  );
}

/* ------------------------------------------------------------------ steps */

function ConnectStepFrame({
  onOpenVoice,
  onTakeTour,
  onComplete,
  onPick,
}: {
  onOpenVoice: () => void;
  onTakeTour: () => void;
  onComplete: (anything: boolean) => Promise<void>;
  onPick: (pick: FirstSeatPick) => void;
}) {
  const t = useT();
  const [anything, setAnything] = useState(false);
  const [hasUnverified, setHasUnverified] = useState(false);
  const [finishing, setFinishing] = useState(false);
  const [checking, setChecking] = useState(true);
  const onConnectedChange = useCallback((any: boolean, isChecking?: boolean, unverified?: boolean) => {
    setAnything(any);
    setChecking(Boolean(isChecking));
    setHasUnverified(Boolean(unverified));
  }, []);
  const canStart = anything || hasUnverified;

  return (
    <>
      <StepHead
        title={t(anything ? "first_run.connect.title" : "first_run.connect.title_connect")}
        lede={t("first_run.connect.lede")}
      />
      <div className="mt-5">
        <ConnectStep onConnectedChange={onConnectedChange} onPick={onPick} />
      </div>
      {!checking && !canStart && (
        <p className="mt-4 text-xs leading-relaxed text-muted-foreground" data-testid="setup-connect-nothing">
          {t("first_run.connect.nothing_yet")}
        </p>
      )}
      <StepFooter
        left={
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <QuietAction onClick={onOpenVoice} className="text-sm" testId="setup-open-voice">
              {t("first_run.connect.configure_voice")}
            </QuietAction>
            <QuietAction onClick={onTakeTour} className="text-sm" testId="setup-take-tour">
              {t("first_run.connect.take_tour")}
            </QuietAction>
          </div>
        }
      >
        <Button
          variant={canStart ? "default" : "outline"}
          disabled={finishing}
          onClick={() => {
            setFinishing(true);
            void onComplete(canStart);
          }}
          data-testid="onboarding-primary"
        >
          {canStart ? t("first_run.connect.start_coding") : t("first_run.connect.later")}
          {finishing ? <Loader2 aria-hidden className="animate-spin" /> : <ArrowRight aria-hidden />}
        </Button>
      </StepFooter>
    </>
  );
}

/** One line of the voice step's list: a label, one plain sentence, a control. */
function SettingRow({
  title,
  detail,
  control,
  testId,
}: {
  title: string;
  detail: string;
  control: ReactNode;
  testId?: string;
}) {
  return (
    <div className="flex items-center gap-4 px-4 py-3.5" data-testid={testId}>
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-foreground">{title}</p>
        <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">{detail}</p>
      </div>
      <div className="shrink-0">{control}</div>
    </div>
  );
}

/** A key combination as keycaps, labelled the way this keyboard prints them. */
function Keycaps({ combo }: { combo: string }) {
  const keys = formatCombo(combo).split(" + ").filter(Boolean);
  return (
    <span className="inline-flex items-center gap-1" data-testid="setup-voice-keys">
      {keys.map((key, i) => (
        <kbd
          key={`${key}-${i}`}
          className="min-w-6 rounded-md border border-border-strong bg-secondary px-1.5 py-0.5 text-center font-mono text-xs text-foreground shadow-[inset_0_-1px_0_hsl(var(--border-strong))]"
        >
          {key}
        </kbd>
      ))}
    </span>
  );
}

/**
 * The Call shortcut, set by pressing it: click the field, hold the keys, let
 * go. Uses the same recorder as Settings, so swallowed key releases and
 * modifier-only chords behave the same everywhere. A combo another shortcut
 * already owns is refused with the reason, before anything is saved.
 */
function CallShortcutRow() {
  const t = useT();
  const { config, saveKeybind } = useKeybinds();
  const saved = config?.keybinds?.call?.trim() ?? "";
  const [capturing, setCapturing] = useState(false);
  const [live, setLive] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const others = useMemo(() => {
    const out: Record<string, string> = {};
    for (const [action, combo] of Object.entries(config?.keybinds ?? {})) {
      if (action !== "call" && combo) out[action] = combo;
    }
    return out;
  }, [config]);

  async function commit(combo: string) {
    setCapturing(false);
    const next = combo.trim().toLowerCase();
    const check = validateCombo(next, others);
    if (check.status === "error") {
      setLive(null);
      setMessage(validationText(check, t) ?? t("first_run.voice.call_refused"));
      return;
    }
    if (next === saved) {
      setLive(null);
      return;
    }
    setSaving(true);
    try {
      await saveKeybind("call", next);
      setMessage(t("first_run.voice.call_saved"));
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setLive(null);
      setSaving(false);
    }
  }

  useChordCapture(capturing, {
    onPreview: setLive,
    onCommit: (combo) => void commit(combo),
    onCancel: () => {
      setLive(null);
      setCapturing(false);
    },
  });

  const shown = live ?? saved;
  return (
    <SettingRow
      testId="setup-voice-call"
      title={t("first_run.voice.call_title")}
      detail={
        capturing
          ? t("first_run.voice.call_recording")
          : (message ?? (saved ? t("first_run.voice.call_detail") : t("first_run.voice.call_none")))
      }
      control={
        <button
          type="button"
          onClick={() => {
            setMessage(null);
            setLive(null);
            setCapturing((c) => !c);
          }}
          disabled={!config || saving}
          // App-level chords stand down while this is set, so the keys being
          // recorded reach the recorder instead of opening something.
          data-keybind-recording={capturing ? "true" : undefined}
          aria-label={t("first_run.voice.call_change")}
          data-testid="setup-voice-call-field"
          className={cn(
            "flex min-h-9 min-w-28 items-center justify-center gap-2 rounded-lg border px-2.5 py-1.5 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50",
            capturing
              ? "border-accent bg-accent-soft"
              : "border-border-strong bg-background hover:bg-secondary",
          )}
        >
          {shown ? (
            <Keycaps combo={shown} />
          ) : (
            <span className="text-xs text-muted-foreground">{t("first_run.voice.call_press")}</span>
          )}
          {saving && <Loader2 aria-hidden className="h-3.5 w-3.5 animate-spin text-muted-foreground" />}
        </button>
      }
    />
  );
}

/**
 * Optional voice & wake-word configuration: voice provider, wake-word
 * activation, Call shortcut, and start at login.
 */
function VoiceStep({
  preview,
  restartRequired,
  onBack,
  onTakeTour,
  onFinish,
  onWakeRestartChange,
}: {
  preview: boolean;
  restartRequired: boolean;
  onBack: () => void;
  onTakeTour: () => void;
  onFinish: () => void;
  onWakeRestartChange: (required: boolean) => void;
}) {
  const t = useT();
  const { config, setWakeActivation } = useWakeWord();
  const autostart = useAutostart();
  const [listening, setListening] = useState<boolean | null>(null);
  const [wakeNote, setWakeNote] = useState<string | null>(null);
  const [startAtLogin, setStartAtLogin] = useState<boolean | null>(null);
  const initialWakeRef = useRef<boolean | null>(null);
  const phrase = config?.phrase.trim() ?? "";
  const on = listening ?? Boolean(config?.enabled && phrase);
  const loginOn = startAtLogin ?? Boolean(autostart.config?.enabled);

  useEffect(() => {
    if (config) {
      if (initialWakeRef.current === null) initialWakeRef.current = Boolean(config.enabled);
      setListening(null);
    }
  }, [config]);

  async function toggleListening(next: boolean) {
    setListening(next);
    setWakeNote(null);
    try {
      const result = await setWakeActivation(next);
      const changed = initialWakeRef.current !== null ? next !== initialWakeRef.current : true;
      onWakeRestartChange(Boolean(result.restart_required) || changed);
      if (!result.persisted && result.message) {
        setWakeNote(
          backendMessage(
            t,
            "settings_view.wake_word.msg",
            result.message_code,
            null,
            result.message,
          ),
        );
      } else if (result.restart_required) {
        setWakeNote(t("first_run.voice.after_restart"));
      }
    } catch (e) {
      setListening(!next);
      setWakeNote((e as Error).message);
    }
  }

  async function toggleLogin(next: boolean) {
    setStartAtLogin(next);
    try {
      await autostart.setEnabled(next);
    } catch {
      setStartAtLogin(!next);
    }
  }

  return (
    <>
      <StepHead title={t("first_run.voice.title")} lede={t("first_run.voice.lede")} />
      <div className="mt-5">
        <Suspense fallback={<Loader2 className="h-4 w-4 animate-spin" />}><OnboardingVoiceProviders /></Suspense>
      </div>
      <div className="mt-5 divide-y divide-border overflow-hidden rounded-lg border border-border bg-popover">
        <SettingRow
          testId="setup-voice-wake"
          title={phrase ? fill(t("first_run.voice.wake_title"), { phrase }) : t("first_run.voice.no_word")}
          detail={config?.wake_available === false ? t("settings_view.wake_word.msg.model_missing")
            : on ? t("first_run.voice.wake_on") : t("first_run.voice.wake_off")}
          control={
            <Switch
              checked={on}
              disabled={!phrase || (!on && config?.wake_available === false)}
              onCheckedChange={(v) => void toggleListening(v)}
              aria-label={t("first_run.voice.wake_switch")}
              data-testid="setup-voice-wake-switch"
            />
          }
        />
        <CallShortcutRow />
        {autostart.config?.supported && (
          <SettingRow
            testId="setup-voice-login"
            title={t("first_run.voice.login_title")}
            detail={t("first_run.voice.login_detail")}
            control={
              <Switch
                checked={loginOn}
                onCheckedChange={(v) => void toggleLogin(v)}
                aria-label={t("first_run.voice.login_title")}
                data-testid="onboarding-autostart"
              />
            }
          />
        )}
      </div>
      {wakeNote && <p className="mt-2 px-1 text-xs text-muted-foreground">{wakeNote}</p>}
      <p className="mt-4 text-xs leading-relaxed text-muted-foreground">
        {preview
          ? t("first_run.voice.preview_note")
          : restartRequired
            ? t("first_run.voice.restart_note")
            : t("first_run.voice.no_restart_note")}
      </p>
      <StepFooter
        left={
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <BackAction onClick={onBack} />
            <QuietAction onClick={onTakeTour} className="text-sm" testId="setup-take-tour">
              {t("first_run.connect.take_tour")}
            </QuietAction>
          </div>
        }
      >
        <Button onClick={onFinish} data-testid="onboarding-start">
          {t("first_run.voice.start")}
          <ArrowRight aria-hidden />
        </Button>
      </StepFooter>
    </>
  );
}
