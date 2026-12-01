import { Loader2, LogIn } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import type { SubscriptionKind } from "@/lib/providerFamilies";
import { SUBSCRIPTION_CLI, connectSubscription, useSubscriptionLogins } from "@/lib/subscriptionLogin";

/** The one "Connect" button for a subscription: API Keys page and model picker. */
export function SubscriptionConnectButton({ kind, installed = true }: { kind: SubscriptionKind; installed?: boolean }) {
  const t = useT();
  const step = useSubscriptionLogins((state) => state.steps[kind]);
  return (
    <Button size="sm" data-testid="subscription-connect" disabled={Boolean(step) || !installed}
      onClick={() => void connectSubscription(kind, t)}>
      {step ? <Loader2 className="animate-spin" /> : <LogIn />}
      {t("providers_page.connect")}
    </Button>
  );
}

/** What to do while a sign-in runs ("Waiting for you…"); null when none runs. */
export function useSubscriptionWaiting(kind: SubscriptionKind | null): string | null {
  const t = useT();
  const step = useSubscriptionLogins((state) => (kind ? state.steps[kind] : undefined));
  return kind && step === "waiting" ? t(`providers_page.login_waiting_${SUBSCRIPTION_CLI[kind].where}`) : null;
}
