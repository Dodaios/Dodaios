import { useState, type ComponentProps } from "react";
import { ProviderLogo } from "@/components/providers/ProviderLogo";
import { ProviderCard } from "@/components/providers/tier/ProviderCard";
import { useT } from "@/i18n";
import { AntigravityVoiceHandoff } from "./AntigravityVoiceHandoff";
import { Segmented, SettingsGroup, SettingsRow } from "./settingsUi";

type Access = "api_key" | "subscription";

export function GeminiLiveAccess(props: ComponentProps<typeof ProviderCard>) {
  const t = useT();
  const [access, setAccess] = useState<Access>("api_key");
  const selector = (
    <Segmented<Access>
      size="xs"
      testId="gemini-live-access"
      label={t("live.billing_method")}
      value={access}
      onChange={setAccess}
      options={[
        { value: "subscription", label: t("providers_page.access_subscription") },
        { value: "api_key", label: t("providers_page.access_api_key") },
      ]}
    />
  );
  if (access === "api_key") return <ProviderCard {...props} accessControl={selector} />;
  return (
    <section aria-label={props.descriptor.label} className="space-y-4 p-4" data-testid="provider-card-gemini-live">
      <h2 className="flex items-center gap-2 text-sm text-foreground" data-testid="provider-row-gemini-live">
        <ProviderLogo providerId={props.descriptor.id} label={props.descriptor.label} size="sm" />
        {props.descriptor.label}
      </h2>
      <SettingsGroup>
        <SettingsRow title={t("providers_page.access_title")} control={selector} />
        <AntigravityVoiceHandoff />
      </SettingsGroup>
    </section>
  );
}
