import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, ChevronDown, Download, Loader2, RefreshCw } from "lucide-react";
import { ProviderLogo } from "@/components/providers/ProviderLogo";
import { BaseUrlField, LocalModelDownloadPanel, OllamaRuntimePanel, ProviderTestControl } from "@/components/providers/ProviderTierSection";
import { Button } from "@/components/ui/button";
import { BrandedSelect } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { getBrainProviderModels, type ProviderDescriptor } from "@/hooks/useProviders";
import { useT } from "@/i18n";
import type { CuratedModel } from "@/lib/agentChatApi";
import { toggled } from "@/lib/agentProviderPrefs";
import { formatBytes } from "@/lib/filePicking";
import { prettyProviderName } from "@/lib/prettyProviderName";
import type { AgentRowStatus } from "@/lib/providerFamilies";
import type { AgentProviders } from "./AgentsTab";
import { KeyField } from "./KeyField";
import type { FamilyAccess } from "./agentAccess";
import { ModelList, ModelListRow, SettingsGroup, SettingsRow, SettingsSection } from "./settingsUi";

/**
 * Whether the tasks the assistant hands off by itself go here. Every company
 * that is on can run an agent; one of them takes the tasks nobody assigned.
 */
export function DefaultRow({ row, label, entry, control, disabled }: {
  row: AgentRowStatus;
  label: string;
  entry: FamilyAccess;
  control: AgentProviders;
  disabled?: boolean;
}) {
  const t = useT();
  const isDefault = row.is_active_brain && entry.on;
  return (
    <SettingsRow
      data-testid={`agent-default-row-${row.jarvis}`}
      title={t("providers_page.default_title")}
      status={!entry.ready ? t("providers_page.agents_needs_access") : undefined}
      control={
        isDefault ? (
          <span className="inline-flex items-center gap-1.5 text-sm font-medium text-foreground">
            <Check aria-hidden="true" className="h-4 w-4 text-accent" />
            {t("providers_page.default_on")}
          </span>
        ) : (
          <Button
            size="sm"
            variant="outline"
            data-testid={`agent-make-default-${row.jarvis}`}
            disabled={disabled || !entry.on || !control.ready || control.busy !== null}
            onClick={() => void control.chooseDefault(row, label)}
          >
            {control.busy === row.jarvis && <Loader2 className="animate-spin" />}
            {t("providers_page.default_make")}
          </Button>
        )
      }
    />
  );
}

/** Visibility is a picker preference. A model without tools is still installed. */
export function AgentModelList({ models, providerId, familyId, control }: {
  models: CuratedModel[];
  providerId: string;
  familyId: string;
  control: AgentProviders;
}) {
  const t = useT();
  const eligible = models.filter((model) => model.tools !== false);
  const hidden = new Set(control.prefs.hidden_models[providerId]);
  const shown = eligible.filter((model) => !hidden.has(model.id)).length;
  const setVisible = (ids: string[], visible: boolean) =>
    void control.save(familyId, { hidden_models: { ...control.prefs.hidden_models, [providerId]: toggled([...hidden], ids, visible) } });
  const busy = !control.ready || control.busy !== null;

  return (
    <ModelList
      header={t("providers_page.models_count").replace("{0}", String(shown)).replace("{1}", String(models.length))}
      action={eligible.length > 0 && (
        <Button
          size="sm"
          variant="ghost"
          className="h-7 text-xs"
          disabled={busy}
          onClick={() => setVisible(eligible.map((model) => model.id), shown === 0)}
        >
          {shown === 0 ? t("providers_page.models_show_all") : t("providers_page.models_hide_all")}
        </Button>
      )}
    >
      {models.map((model) => (
        <ModelListRow
          key={model.id}
          name={model.label || model.id}
          id={model.id}
          note={model.note ?? (model.efforts?.length ? t("providers_page.models_reasoning") : null)}
          muted={model.tools === false || hidden.has(model.id)}
          control={model.tools === false ? (
            <span className="text-xs text-muted-foreground">{t("providers_page.no_tools")}</span>
          ) : (
            <Switch
              checked={!hidden.has(model.id)}
              disabled={busy}
              onCheckedChange={(on) => setVisible([model.id], on)}
              aria-label={model.label || model.id}
            />
          )}
        />
      ))}
    </ModelList>
  );
}

interface InstalledModel {
  name: string;
  size_bytes: number;
  capabilities: string[];
}

async function localModels(descriptor: ProviderDescriptor, signal: AbortSignal, refresh: boolean): Promise<CuratedModel[]> {
  if (!descriptor.supports_model_pull) {
    const result = await getBrainProviderModels(descriptor.id, true);
    // A forced catalog read falls back to stale or static choices on failure.
    if (result.source !== "live" || !Array.isArray(result.models)) throw new Error("Local model catalog unavailable");
    return result.models;
  }

  const url = `/api/providers/${encodeURIComponent(descriptor.id)}/local-models/inventory`;
  const response = await fetch(refresh ? `${url}?refresh=true` : url, { signal });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const data: { models: InstalledModel[]; error?: string | null } = await response.json();
  if (data.error || !Array.isArray(data.models)) throw new Error("Local inventory unavailable");
  return data.models.map(({ name, size_bytes, capabilities }) => ({
    id: name,
    label: name,
    note: size_bytes > 0 ? formatBytes(size_bytes) : undefined,
    vision: capabilities?.length ? capabilities.includes("vision") : null,
    tools: capabilities?.length ? capabilities.includes("completion") && capabilities.includes("tools") : null,
  }));
}

export const LOCAL_MODELS_KEY = ["apikeys", "local-models"] as const;

export function LocalAgentProvider({ row, descriptor, entry, control, onChanged }: {
  row: AgentRowStatus;
  descriptor?: ProviderDescriptor;
  entry: FamilyAccess;
  control: AgentProviders;
  onChanged: () => Promise<void>;
}) {
  const t = useT();
  const client = useQueryClient();
  const [browse, setBrowse] = useState(false);
  const id = row.jarvis;
  const configured = Boolean(descriptor && (!descriptor.supports_base_url || descriptor.base_url || descriptor.default_base_url));
  const inventory = useQuery({
    queryKey: [...LOCAL_MODELS_KEY, id, descriptor?.base_url],
    // Respect the shared server snapshot on open. Only an explicit refresh
    // or a completed download needs to bypass it.
    queryFn: ({ queryKey, signal }) =>
      localModels(descriptor!, signal, client.getQueryState(queryKey)?.isInvalidated === true),
    enabled: configured,
    retry: false,
    refetchOnWindowFocus: false,
    gcTime: 0,
  });
  const refresh = () => {
    void client.invalidateQueries({ queryKey: [...LOCAL_MODELS_KEY, id] });
  };
  useEffect(() => {
    if (!inventory.isSuccess) return;
    // The agent picker can still hold a ten-minute-old catalog after a pull.
    client.setQueryData(["society", "model-menu", "live", id], inventory.data);
  }, [client, id, inventory.data, inventory.isSuccess]);
  if (!descriptor) return <p role="status" className="text-xs text-muted-foreground">{t("providers_page.loading")}</p>;

  const pullable = descriptor.supports_model_pull;
  const label = pullable ? prettyProviderName(id) : t("providers_page.compatible_server");
  const models = inventory.isError ? [] : inventory.data ?? [];
  const hidden = new Set(control.prefs.hidden_models[id]);
  const offered = models.filter((model) => model.tools !== false && !hidden.has(model.id));
  const active = row.is_active_brain && entry.on;
  return (
    <SettingsSection
      plain
      data-testid={`local-provider-${id}`}
      icon={<ProviderLogo providerId={id} label={label} size="sm" className="h-5 w-5" />}
      title={label}
      headerAction={configured && (
        <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" disabled={inventory.isFetching} onClick={refresh}>
          {inventory.isFetching ? <Loader2 className="animate-spin" /> : <RefreshCw />}
          {t("apikeys_model.refresh")}
        </Button>
      )}
    >
      {configured && (
        <div data-testid={`agent-models-${id}`} aria-busy={inventory.isFetching}>
          {models.length ? (
            <AgentModelList models={models} providerId={id} familyId={entry.family.id} control={control} />
          ) : (
            <SettingsGroup className="space-y-3 px-4 py-3 text-xs text-muted-foreground" divided={false}>
              <p role={inventory.isError ? "alert" : "status"}>
                {inventory.isPending ? t("providers_page.models_loading")
                  : inventory.isError ? t("providers_page.local_unreachable")
                  : pullable ? t("providers_page.local_empty") : t("apikeys_model.no_models")}
              </p>
              {pullable && inventory.isError && <OllamaRuntimePanel providerId={id} onChanged={refresh} />}
            </SettingsGroup>
          )}
        </div>
      )}
      {pullable && !inventory.isError && (
        <details className="group px-1 text-xs" onToggle={(event) => { if (event.currentTarget.open) setBrowse(true); }}>
          <summary className="flex cursor-pointer list-none items-center gap-2 py-1 text-muted-foreground hover:text-foreground [&::-webkit-details-marker]:hidden">
            <Download className="h-3.5 w-3.5" />
            {t("providers_page.download_models")}
            <ChevronDown className="h-3.5 w-3.5 group-open:rotate-180" />
          </summary>
          {browse && <LocalModelDownloadPanel key={descriptor.base_url} descriptor={descriptor} onChanged={refresh} />}
        </details>
      )}
      <SettingsGroup>
        {(configured || active) && (
          <DefaultRow row={row} label={label} entry={entry} control={control} disabled={!offered.length} />
        )}
        {active && (offered.length > 0 || control.model) && (
          <SettingsRow title={t("providers_page.default_model")}>
            <BrandedSelect
              testId={`agent-default-model-${id}`}
              ariaLabel={t("providers_page.default_model")}
              value={control.model}
              disabled={control.busy !== null || !control.ready}
              options={[
                { value: "", label: t("providers_page.provider_default") },
                ...offered.map((model) => ({ value: model.id, label: model.label || model.id })),
              ]}
              onValueChange={(value) => void control.chooseModel(value)}
            />
          </SettingsRow>
        )}
        {descriptor.supports_base_url && (
          <div className="px-4 py-3">
            <BaseUrlField descriptor={descriptor} onChanged={onChanged} />
          </div>
        )}
        {descriptor.secret_keys.map((slot) => (
          <KeyField
            key={slot}
            slot={slot}
            present={Boolean(descriptor.secrets_set[slot])}
            providerLabel={label}
            description={t("apikeys_view.local_optional_key_hint")}
            onChanged={async () => {
              await onChanged();
              if (configured) refresh();
            }}
            testId={`${id}-key`}
          />
        ))}
        {configured && (
          <SettingsRow
            title={t("providers_page.connection")}
            control={
              <ProviderTestControl
                key={`${descriptor.base_url}:${inventory.dataUpdatedAt}:${inventory.errorUpdatedAt}`}
                providerId={id}
                providerLabel={label}
                section={descriptor.tier}
                active={descriptor.active}
              />
            }
          />
        )}
      </SettingsGroup>
    </SettingsSection>
  );
}
