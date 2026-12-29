import { useState } from "react";
import { Loader2, Plus, X } from "lucide-react";
import { LoginFlowBox } from "@/components/AgentAccountsPanel";
import { ProviderLogo } from "@/components/providers/ProviderLogo";
import { useSubscriptionWaiting } from "@/components/providers/SubscriptionConnectButton";
import { fill, useLocaleChunk, useT } from "@/i18n";
import type { AccountPlatformGroup } from "@/lib/agentAccountsApi";
import { SUBSCRIPTION_CLI, connectSubscription, useSubscriptionLogins } from "@/lib/subscriptionLogin";
import {
  addSeat,
  cancelSeatLogin,
  keepDuplicate,
  receive,
  replaceDuplicate,
  signIn,
  signInInTerminal,
  useSeatLogin,
  type SeatLogin,
} from "./seatLogin";

const FOCUS = "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
const ROW = `flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[12px] hover:bg-secondary disabled:opacity-60 ${FOCUS}`;
const SMALL_BUTTON = `inline-flex h-6 items-center rounded-md border border-border px-2 text-[11px] text-foreground hover:bg-secondary ${FOCUS}`;

/** The one login of a CLI that cannot hold several, so it is offered only while it is missing. */
const SINGLE_LOGIN = "antigravity";

/**
 * The end of the Subscriptions tab: pick a CLI and sign in to one more
 * subscription right here. Any CLI the backend can hold several logins for is
 * offered, signed in or not.
 */
export function AddSubscription({ platforms }: { platforms: AccountPlatformGroup[] }) {
  const t = useT();
  const login = useSeatLogin((state) => state.login);
  const [picking, setPicking] = useState(false);
  if (login) return <SeatLoginBox login={login} />;
  if (!picking) {
    return (
      <div className="px-2 py-2">
        <button type="button" data-testid="subscription-add" onClick={() => setPicking(true)}
          className={`${ROW} text-muted-foreground hover:text-foreground`}>
          <Plus className="h-3.5 w-3.5 shrink-0" aria-hidden />
          {t("ide_side_panel.subscriptions.add.button")}
        </button>
      </div>
    );
  }
  const single = platforms.some((group) => group.platform === SINGLE_LOGIN);
  return (
    <section data-testid="subscription-add-picker" aria-label={t("ide_side_panel.subscriptions.add.button")} className="px-2 py-2"
      onKeyDown={(event) => { if (event.key === "Escape") setPicking(false); }}>
      <header className="flex items-center gap-2 px-2 pb-1">
        <h3 className="min-w-0 flex-1 text-[12px] font-semibold text-foreground">{t("ide_side_panel.subscriptions.add.pick")}</h3>
        <button type="button" aria-label={t("agent_accounts.cancel")} onClick={() => setPicking(false)}
          className={`shrink-0 rounded-md p-1 text-muted-foreground hover:text-foreground ${FOCUS}`}>
          <X className="h-3.5 w-3.5" aria-hidden />
        </button>
      </header>
      <ul className="space-y-0.5">
        {platforms.filter((group) => group.platform !== SINGLE_LOGIN).map((group, index) => (
          <li key={group.platform}>
            <button type="button" autoFocus={index === 0} data-testid={`subscription-add-${group.platform}`} className={ROW}
              onClick={() => { setPicking(false); void addSeat(group); }}>
              <ProviderLogo providerId={group.platform} label={group.display_name || group.platform} size="sm" />
              <span className="truncate">{group.display_name || group.platform}</span>
            </button>
          </li>
        ))}
        {!single && <li><SingleLoginRow /></li>}
      </ul>
    </section>
  );
}

/** Antigravity keeps one Google login, which its own CLI asks for in a terminal window. */
function SingleLoginRow() {
  const t = useT();
  const wordsReady = useLocaleChunk("providers");
  const step = useSubscriptionLogins((state) => state.steps[SINGLE_LOGIN]);
  const waiting = useSubscriptionWaiting(SINGLE_LOGIN);
  const { name } = SUBSCRIPTION_CLI[SINGLE_LOGIN];
  return (
    <button type="button" data-testid={`subscription-add-${SINGLE_LOGIN}`} disabled={!wordsReady || !!step} className={ROW}
      onClick={() => void connectSubscription(SINGLE_LOGIN, t)}>
      <ProviderLogo providerId={SINGLE_LOGIN} label={name} size="sm" />
      <span className="flex min-w-0 flex-1 flex-col leading-tight">
        <span className="truncate">{name}</span>
        {wordsReady && waiting && <span role="status" className="text-[11px] text-muted-foreground">{waiting}</span>}
      </span>
      {step && <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin motion-reduce:animate-none" aria-hidden />}
    </button>
  );
}

function SeatLoginBox({ login }: { login: SeatLogin }) {
  const t = useT();
  return (
    <section data-testid="subscription-add-login" className="space-y-2 px-4 py-3">
      <header className="flex items-center gap-2">
        <ProviderLogo providerId={login.platform} label={login.tool} size="sm" />
        <h3 className="min-w-0 flex-1 truncate text-[12px] font-semibold text-foreground">
          {fill(t("ide_side_panel.subscriptions.add.connecting"), { tool: login.tool })}
        </h3>
      </header>
      {login.duplicate ? (
        <div data-testid="subscription-add-duplicate" role="status" className="space-y-2 text-[11.5px] text-muted-foreground">
          <p>{fill(t("ide_side_panel.subscriptions.add.duplicate"), { account: login.duplicate })}</p>
          <div className="flex flex-wrap gap-2">
            <button type="button" className={SMALL_BUTTON} onClick={() => void replaceDuplicate()}>
              {t("ide_side_panel.subscriptions.add.other_account")}
            </button>
            <button type="button" className={SMALL_BUTTON} onClick={keepDuplicate}>
              {t("ide_side_panel.subscriptions.add.keep")}
            </button>
          </div>
        </div>
      ) : login.flow ? (
        <LoginFlowBox
          className="ml-0"
          flow={login.flow}
          onFlow={receive}
          onClose={() => void cancelSeatLogin()}
          onRetry={() => void signIn()}
          onFallback={() => void signInInTerminal()}
        />
      ) : (
        <p role="status" className="flex items-center gap-2 text-[11.5px] text-muted-foreground">
          <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden />
          {t("agent_accounts.flow.starting")}
        </p>
      )}
    </section>
  );
}
