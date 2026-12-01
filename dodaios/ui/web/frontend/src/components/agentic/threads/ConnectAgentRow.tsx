import { SubscriptionConnectButton, useSubscriptionWaiting } from "@/components/providers/SubscriptionConnectButton";
import { Button } from "@/components/ui/button";
import { useLocaleChunk, useT } from "@/i18n";
import { isApiRunner } from "@/lib/agentChatApi";
import { subscriptionOfRunner } from "@/lib/subscriptionLogin";
import type { ProviderOption } from "@/store/agentChat";
import { useEventStore } from "@/store/events";

/** Whether the picker can offer a way to connect this agent. */
export function canConnect(provider: ProviderOption): boolean {
  if (provider.connected) return false;
  // Any other CLI keeps its own login: only its installation can be missing.
  return Boolean(subscriptionOfRunner(provider.runner)) || isApiRunner(provider.runner) || provider.cli_installed === true;
}

/**
 * Above an unconnected agent's models: its state and one button, drawn like
 * the account row on the API Keys page. A subscription signs in right here.
 * A key, or a CLI that is not installed yet, is set up on that page.
 */
export function ConnectAgentRow({ provider, name }: { provider: ProviderOption; name: string }) {
  const t = useT();
  // The same words as on the API Keys page, which loads them only when it opens.
  const stringsReady = useLocaleChunk("providers");
  const setActiveSection = useEventStore((state) => state.setActiveSection);
  const kind = subscriptionOfRunner(provider.runner);
  const waiting = useSubscriptionWaiting(kind);
  const missing = provider.cli_installed === false;
  if (!stringsReady) return null;
  return (
    <div className="flex shrink-0 items-center gap-3 border-b border-border px-4 py-3" data-testid={`connect-agent-${provider.id}`}>
      <div className="min-w-0 flex-1 space-y-1">
        <p className="truncate text-sm font-medium text-foreground">{name}</p>
        <p className="text-xs text-muted-foreground" role="status">
          {waiting ?? t(missing ? "providers_page.not_installed" : "providers_page.not_signed_in")}
        </p>
      </div>
      {kind && !missing
        ? <SubscriptionConnectButton kind={kind} />
        : <Button size="sm" variant="outline" data-testid="connect-agent-open-keys" onClick={() => setActiveSection("apikeys")}>
            {t("agent_chat.open_api_keys")}
          </Button>}
    </div>
  );
}
