import { useEffect } from "react";
import { PlugZap } from "lucide-react";

import { Button } from "@/components/ui/button";
import { fill, useT } from "@/i18n";
import { SUBSCRIPTION_CHANGED } from "@/lib/subscriptionEvents";
import { useEventStore } from "@/store/events";
import { useFirstSeatStore } from "@/store/firstSeat";

/** A sign-in ends in another window, so coming back to this one asks again. */
const RECHECK = [SUBSCRIPTION_CHANGED, "jarvis:secret-configured", "focus"] as const;

/** Keep the first-seat state current while the conversation has no answer yet (`active`). */
export function useFirstSeat(active: boolean): void {
  const connected = useEventStore((s) => s.connected);
  const refresh = useFirstSeatStore((s) => s.refresh);
  useEffect(() => {
    if (!active || !connected) return;
    const recheck = () => void refresh();
    recheck();
    for (const event of RECHECK) window.addEventListener(event, recheck);
    return () => {
      for (const event of RECHECK) window.removeEventListener(event, recheck);
      // From here on the conversation's own answers say how its provider does.
      useFirstSeatStore.setState({ state: null, label: "" });
    };
  }, [active, connected, refresh]);
}

/** Above the empty chat's input: nothing can answer yet, or only a CLI nobody can vouch for. */
export function ConnectAiNotice() {
  const t = useT();
  const state = useFirstSeatStore((s) => s.state);
  const provider = useFirstSeatStore((s) => s.label);
  const setActiveSection = useEventStore((s) => s.setActiveSection);
  if (state !== "missing" && state !== "unverified") return null;
  const missing = state === "missing";
  return (
    <div
      role="status"
      data-testid="connect-ai-notice"
      data-state={state}
      className="dodaios-chat-column flex flex-wrap items-center gap-3 rounded-xl border border-border bg-card px-4 py-3"
    >
      <PlugZap aria-hidden className="h-4 w-4 shrink-0 text-muted-foreground" />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-foreground">
          {missing ? t("home.connect_title") : fill(t("home.unverified_title"), { provider })}
        </p>
        <p className="mt-0.5 text-xs text-muted-foreground">
          {t(missing ? "home.connect_body" : "home.unverified_body")}
        </p>
      </div>
      <Button
        size="sm"
        variant={missing ? "default" : "outline"}
        data-testid="connect-ai-action"
        onClick={() => setActiveSection("apikeys")}
      >
        {t("home.connect_action")}
      </Button>
    </div>
  );
}
