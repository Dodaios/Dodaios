/**
 * Settings -> Subscriptions: what the person's AI plans include besides the
 * chat, how to switch each part on, and Google Colab in the app itself.
 */
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ExternalLink } from "lucide-react";
import { ProviderLogo } from "@/components/providers/ProviderLogo";
import { useRunLocale } from "@/components/runs/format";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { fill, useLocaleChunk, useT } from "@/i18n";
import { fetchAgentAccounts, groupFor } from "@/lib/agentAccountsApi";
import { openExternalUrl } from "@/lib/openExternal";
import { useEventStore } from "@/store/events";
import { SettingsCard, SettingsPage, SettingsRow, SettingsSection } from "@/views/settings/SettingsLayout";
import { ColabRow, useColab } from "@/views/subscriptions/ColabRow";
import { PLAN_FAMILIES, hasEnded, readUsed, writeUsed, type Benefit } from "@/views/subscriptions/benefits";

export function SubscriptionsView() {
  const t = useT();
  const ready = useLocaleChunk("subscriptions");
  const setActiveSection = useEventStore((s) => s.setActiveSection);
  const [used, setUsed] = useState(readUsed);
  const accounts = useQuery({ queryKey: ["agent-accounts"], queryFn: fetchAgentAccounts, retry: false });
  const colab = useColab();
  if (!ready) return null;

  const now = new Date();
  const families = PLAN_FAMILIES.map((family) => ({
    ...family,
    benefits: family.benefits.filter((benefit) => !hasEnded(benefit, now)),
  }));
  const offered = families.flatMap((family) => family.benefits.map((benefit) => benefit.id));
  // Colab says itself whether it is in use, so it counts without a switch.
  const count = offered.filter((id) => used.includes(id)).length + (colab.data?.state === "ready" ? 1 : 0);

  const mark = (id: string, on: boolean) => {
    const next = on ? [...used, id] : used.filter((other) => other !== id);
    setUsed(next);
    writeUsed(next);
  };

  return (
    <div data-testid="subscriptions-view" className="h-full min-h-0">
      <SettingsPage
        title={t("subscriptions.title")}
        description={t("subscriptions.subtitle")}
        actions={
          <span data-testid="subscriptions-count" className="text-xs tabular-nums text-muted-foreground">
            {fill(t("subscriptions.count"), { used: count, total: offered.length + 1 })}
          </span>
        }
      >
        {families.map((family) => {
          const signedIn = groupFor(accounts.data ?? null, family.platform)?.accounts.some((a) => a.connected);
          return (
            <SettingsSection
              key={family.id}
              title={
                <span className="flex items-center gap-2">
                  <ProviderLogo providerId={family.logo} label={family.name} size="sm" />
                  {family.name}
                </span>
              }
              actions={
                !accounts.data ? undefined : signedIn ? (
                  <span className="text-xs text-success">{t("subscriptions.signed_in")}</span>
                ) : (
                  <Button size="sm" variant="ghost" onClick={() => setActiveSection("apikeys")}>
                    {t("subscriptions.connect")}
                  </Button>
                )
              }
            >
              <SettingsCard>
                {family.id === "google" && <ColabRow />}
                {family.benefits.map((benefit) => (
                  <BenefitRow
                    key={benefit.id}
                    benefit={benefit}
                    used={used.includes(benefit.id)}
                    onUsed={(on) => mark(benefit.id, on)}
                  />
                ))}
              </SettingsCard>
            </SettingsSection>
          );
        })}
        <p className="text-xs text-muted-foreground">{t("subscriptions.footer")}</p>
      </SettingsPage>
    </div>
  );
}

function BenefitRow({
  benefit,
  used,
  onUsed,
}: {
  benefit: Benefit;
  used: boolean;
  onUsed: (on: boolean) => void;
}) {
  const t = useT();
  const locale = useRunLocale();
  const title = t(`subscriptions.benefit.${benefit.id}`);
  return (
    <SettingsRow
      testId={`benefit-${benefit.id}`}
      title={
        <>
          {title} <span className="font-normal text-muted-foreground">· {benefit.plans}</span>
        </>
      }
      description={
        <>
          <p>{t(`subscriptions.benefit.${benefit.id}_body`)}</p>
          {benefit.endsOn && (
            <p className="mt-1 text-warning">
              {fill(t("subscriptions.ends"), {
                date: new Date(`${benefit.endsOn}T12:00`).toLocaleDateString(locale, { dateStyle: "long" }),
              })}
            </p>
          )}
          {benefit.warning && <p className="mt-1 text-warning">{t(`subscriptions.benefit.${benefit.id}_warning`)}</p>}
        </>
      }
      control={
        <>
          <Button
            size="sm"
            variant="outline"
            aria-label={`${t("subscriptions.open")}: ${title}`}
            onClick={() => void openExternalUrl(benefit.url)}
          >
            <ExternalLink aria-hidden />
            {t("subscriptions.open")}
          </Button>
          <label className="flex items-center gap-2 text-xs text-muted-foreground">
            <Switch checked={used} onCheckedChange={onUsed} aria-label={`${t("subscriptions.used")}: ${title}`} />
            {t("subscriptions.used")}
          </label>
        </>
      }
    />
  );
}
