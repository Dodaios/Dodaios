import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { BrandedSelect } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { useT } from "@/i18n";
import { SettingsRow, SettingsSection } from "./settingsUi";

export interface GeminiCallOptions {
  voice: string;
  interruptions: boolean;
  speed: number;
  thinking_model: string;
  instructions: string;
}

interface OptionsState {
  options: GeminiCallOptions;
  voices: string[];
  speed_range: [number, number];
  default_thinking_model: string;
}

export interface ThinkingModel {
  id: string;
  label: string;
  family: string;
  effort: string;
}

const optionsKey = ["gemini-live-options"] as const;
const modelsKey = ["gemini-live-models"] as const;
const SPEEDS = [0.8, 0.9, 1, 1.1, 1.25, 1.5];
const EFFORT_ORDER = ["minimal", "low", "medium", "high", "xhigh", "max"];
const capitalize = (value: string) => value.charAt(0).toUpperCase() + value.slice(1);
const speedLabel = (value: number) => `${String(value).replace(/\.?0+$/, "")}×`;

const rank = (model: ThinkingModel) => {
  const index = EFFORT_ORDER.indexOf(model.effort);
  return index < 0 ? EFFORT_ORDER.length : index;
};
/** From the quickest variant of a model to the most thorough one. */
const byEffort = (variants: ThinkingModel[]) => [...variants].sort((a, b) => rank(a) - rank(b));
/** The effort in Google's own spelling ("XHigh"), as its listing names the model. */
const effortLabel = (model: ThinkingModel) =>
  /\(([^)]+)\)\s*$/.exec(model.label)?.[1] ?? capitalize(model.effort);

/**
 * What a call on the Google subscription can be set to: the voice, talking
 * over the answer, the speaking speed, the model that thinks and uses tools,
 * and the person's own rules. The same rows as the GPT-Live card, so the two
 * subscriptions read alike. Each choice is saved at once and used by the next
 * call; the live model itself is Google's to pick and is said so.
 */
export function GeminiSubscriptionOptions() {
  const t = useT();
  const cache = useQueryClient();
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [draft, setDraft] = useState<string | null>(null);
  const [showInstructions, setShowInstructions] = useState(false);
  const state = useQuery<OptionsState | null>({
    queryKey: optionsKey,
    queryFn: async ({ signal }) => {
      const response = await fetch("/api/voice/gemini/options", { signal, cache: "no-store" });
      // A backend from before these options: the access rows above still work.
      if (response.status === 404) return null;
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      return (await response.json()) as OptionsState;
    },
    retry: false,
  });
  const models = useQuery<ThinkingModel[]>({
    queryKey: modelsKey,
    queryFn: async ({ signal }) => {
      const response = await fetch("/api/voice/gemini/models", { signal, cache: "no-store" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      return ((await response.json()) as { models: ThinkingModel[] }).models;
    },
    enabled: Boolean(state.data),
    staleTime: 300_000,
    retry: false,
  });
  if (state.isError)
    return <p role="alert" className="px-1 text-xs text-destructive">{t("google_live.options_load_error")}</p>;
  // An answer without the saved choices (an older or a stand-in backend) shows nothing.
  if (!state.data?.options) return null;
  const { options, voices, default_thinking_model: fastest } = state.data;
  const listed = models.data ?? [];

  async function save(patch: Partial<GeminiCallOptions>) {
    if (saving || !state.data) return;
    const next = { ...options, ...patch };
    setSaving(true);
    setMessage("");
    setError("");
    try {
      const response = await fetch("/api/voice/gemini/options", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(next),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      cache.setQueryData<OptionsState>(optionsKey, (await response.json()) as OptionsState);
      setDraft(null);
      setMessage(t("live.saved"));
    } catch {
      setError(t("google_live.options_save_error"));
    } finally {
      setSaving(false);
    }
  }

  const chosen = listed.find((model) => model.id === options.thinking_model);
  const family = options.thinking_model ? chosen?.family ?? options.thinking_model : "";
  const families = [...new Set(listed.map((model) => model.family))];
  const variants = byEffort(listed.filter((model) => model.family === family && model.effort));
  const quickest = listed.find((model) => model.id === fastest);
  const modelOptions = [
    // The model's name goes under the label: beside it, the picker cut the label off.
    { value: "", label: t("google_live.thinking_fastest"), description: quickest?.family },
    ...families.map((name) => ({ value: name, label: name })),
  ];
  // A saved model the account no longer lists stays visible instead of vanishing.
  if (family && !families.includes(family)) modelOptions.push({ value: family, label: family });
  const effort = options.thinking_model ? chosen?.effort ?? "" : quickest?.effort ?? "";
  const effortOptions = (options.thinking_model ? variants : quickest ? [quickest] : [])
    .map((model) => ({ value: model.effort, label: effortLabel(model) }));
  const chooseFamily = (name: string) => {
    if (!name) return void save({ thinking_model: "" });
    const members = listed.filter((model) => model.family === name);
    const same = members.find((model) => model.effort && model.effort === effort);
    // A call waits on every answer of this model: start on its quickest variant.
    const pick = same ?? byEffort(members).at(0);
    if (pick) void save({ thinking_model: pick.id });
  };
  const speeds = SPEEDS.includes(options.speed) ? SPEEDS : [...SPEEDS, options.speed].sort((a, b) => a - b);
  const instructions = draft ?? options.instructions;

  return (
    <div className="space-y-6" data-testid="gemini-subscription-options">
      <SettingsSection title={t("live.conversation_heading")}>
        <SettingsRow
          title={t("live.voice")}
          control={
            <BrandedSelect
              className="w-60"
              testId="gemini-live-voice"
              value={options.voice}
              disabled={saving}
              onValueChange={(voice) => void save({ voice })}
              ariaLabel={t("live.voice")}
              options={[
                { value: "", label: t("google_live.voice_default") },
                ...voices.map((voice) => ({ value: voice, label: voice })),
              ]}
            />
          }
        />
        <SettingsRow
          title={<label htmlFor="gemini-live-interruptions">{t("google_live.interruptions")}</label>}
          description={t("google_live.interruptions_hint")}
          control={
            <Switch
              id="gemini-live-interruptions"
              checked={options.interruptions}
              disabled={saving}
              onCheckedChange={(interruptions) => void save({ interruptions })}
              aria-label={t("google_live.interruptions")}
            />
          }
        />
        <SettingsRow
          title={t("google_live.speed")}
          control={
            <BrandedSelect
              className="w-60"
              testId="gemini-live-speed"
              value={String(options.speed)}
              disabled={saving}
              onValueChange={(speed) => void save({ speed: Number(speed) })}
              ariaLabel={t("google_live.speed")}
              options={speeds.map((speed) => ({
                value: String(speed),
                label: speed === 1 ? `${speedLabel(speed)} · ${t("google_live.speed_normal")}` : speedLabel(speed),
              }))}
            />
          }
        />
        <SettingsRow
          title={t("google_live.live_model")}
          description={t("google_live.live_model_hint")}
          control={<span className="text-sm text-muted-foreground">{t("google_live.live_model_fixed")}</span>}
        />
      </SettingsSection>

      <SettingsSection title={t("live.thinking_heading")}>
        <SettingsRow
          title={t("live.thinking_model")}
          description={t("google_live.thinking_hint")}
          control={
            <BrandedSelect
              className="w-60"
              testId="gemini-live-thinking-model"
              value={family}
              disabled={saving}
              onValueChange={chooseFamily}
              ariaLabel={t("live.thinking_model")}
              searchPlaceholder={t("live.search_models")}
              options={modelOptions}
            />
          }
        />
        <SettingsRow
          title={t("live.reasoning")}
          control={
            <BrandedSelect
              className="w-60"
              testId="gemini-live-effort"
              value={effort}
              disabled={saving || !options.thinking_model || effortOptions.length < 2}
              onValueChange={(selected) => {
                const pick = variants.find((model) => model.effort === selected);
                if (pick) void save({ thinking_model: pick.id });
              }}
              ariaLabel={t("live.reasoning")}
              placeholder={t("live.model_default")}
              options={effortOptions}
            />
          }
        />
      </SettingsSection>

      <SettingsSection title={t("providers_page.instructions_title")}>
        <SettingsRow
          title={t("providers_page.instructions_row")}
          status={options.instructions.trim()
            ? t("providers_page.instructions_set") : t("google_live.instructions_none")}
          control={
            <Button size="sm" variant="outline" data-testid="gemini-live-instructions-toggle"
              onClick={() => setShowInstructions((open) => !open)}>
              {showInstructions ? t("providers_page.instructions_hide") : t("providers_page.instructions_edit")}
            </Button>
          }
        />
        {showInstructions ? (
          <div className="space-y-3 px-4 py-3">
            <label className="block space-y-1.5">
              <span className="block text-xs text-muted-foreground">{t("google_live.instructions_label")}</span>
              <Textarea rows={3} maxLength={4000} value={instructions}
                onChange={(event) => { setDraft(event.target.value); setMessage(""); setError(""); }} />
            </label>
            {instructions !== options.instructions ? (
              <div className="flex justify-end">
                <Button size="sm" disabled={saving} onClick={() => void save({ instructions })}>
                  {t("live.save_changes")}
                </Button>
              </div>
            ) : null}
          </div>
        ) : null}
      </SettingsSection>

      {models.isError ? <p role="alert" className="px-1 text-xs text-destructive">{t("google_live.models_failed")}</p> : null}
      {error ? <p role="alert" className="px-1 text-xs text-destructive">{error}</p> : null}
      {message ? <p role="status" className="px-1 text-xs text-muted-foreground">{message}</p> : null}
    </div>
  );
}
