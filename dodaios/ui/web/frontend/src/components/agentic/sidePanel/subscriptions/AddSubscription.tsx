import { lazy, Suspense, useState, type ReactNode } from "react";
import { Loader2, Plus, X } from "lucide-react";
import { LoginFlowBox } from "@/components/AgentAccountsPanel";
import { AgentMark } from "@/components/agentic/AgentMark";
import { ProviderLogo, providerFamily } from "@/components/providers/ProviderLogo";
import { fill, useLocaleChunk, useT } from "@/i18n";
import type { AccountPlatformGroup, AgentAccountsResponse, SingleLogin } from "@/lib/agentAccountsApi";
import { recheckAgent } from "@/lib/agenticIdeApi";
import type { SubscriptionKind } from "@/lib/providerFamilies";
import { SUBSCRIPTION_CHANGED } from "@/lib/subscriptionEvents";
import { connectSubscription, useSubscriptionLogins } from "@/lib/subscriptionLogin";
import { KeyField } from "@/views/apikeys/KeyField";
import { SettingsGroup } from "@/views/apikeys/settingsUi";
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
import { loginGroup } from "./subscriptionsModel";

// The installer runs in a terminal: xterm loads only when one is needed.
const AgentInstallDialog = lazy(() =>
  import("@/components/agentic/AgentInstallDialog").then((module) => ({ default: module.AgentInstallDialog })));

const FOCUS = "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
const ROW = `flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[12px] hover:bg-secondary disabled:opacity-60 ${FOCUS}`;
const SMALL_BUTTON = `inline-flex h-6 items-center rounded-md border border-border px-2 text-[11px] text-foreground hover:bg-secondary ${FOCUS}`;

/** The company's mark, or the tool's own where the company has none here. */
export function ToolMark({ platform, label }: { platform: string; label: string }) {
  return providerFamily(platform)
    ? <ProviderLogo providerId={platform} label={label} size="sm" />
    : <AgentMark agent={platform} label={label} size="sm" variant="plain" />;
}

/**
 * The end of the Subscriptions tab: pick a CLI and sign in to one more
 * subscription right here. Every subscription the backend knows is offered:
 * the CLIs that hold several, and the ones that hold a single login. A CLI
 * that is not installed yet is installed first.
 */
export function AddSubscription({ accounts }: { accounts: AgentAccountsResponse }) {
  const t = useT();
  const wordsReady = useLocaleChunk("providers");
  const login = useSeatLogin((state) => state.login);
  const steps = useSubscriptionLogins((state) => state.steps);
  const [picking, setPicking] = useState(false);
  const [checking, setChecking] = useState("");
  const [installing, setInstalling] = useState<{ platform: string; name: string; next: () => void } | null>(null);
  const [keyFor, setKeyFor] = useState("");
  const singles = accounts.single_logins ?? [];
  const several = accounts.platforms.filter((group) =>
    // A backend without the list still sends the one Google login as a group.
    accounts.single_logins ? !singles.some((item) => item.platform === group.platform) : group.platform !== "antigravity");

  if (login) return <SeatLoginBox login={login} />;
  const key = singles.find((item) => item.platform === keyFor);
  if (key && wordsReady) return <KeyBox login={key} onClose={() => setKeyFor("")} />;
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

  const choose = async (platform: string, name: string, next: () => void) => {
    setChecking(platform);
    // Without an answer the sign-in goes ahead: it says itself what is missing.
    const found = await recheckAgent(platform).catch(() => null);
    setChecking("");
    if (found && !found.installed) setInstalling({ platform, name, next });
    else next();
  };
  const guided = (group: AccountPlatformGroup) => () => { setPicking(false); void addSeat(group); };
  const signInTo = (item: SingleLogin) => {
    if (item.sign_in === "guided") return guided(loginGroup(item));
    if (item.sign_in === "key") return () => { setPicking(false); setKeyFor(item.platform); };
    return () => void connectSubscription(item.platform as SubscriptionKind, t);
  };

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
      <ul className="grid grid-cols-2 gap-0.5">
        {several.map((group, index) => {
          const name = group.display_name || group.platform;
          return (
            <ToolRow key={group.platform} platform={group.platform} name={name} autoFocus={index === 0}
              busy={checking === group.platform} disabled={!!checking}
              onClick={() => void choose(group.platform, name, guided(group))} />
          );
        })}
        {singles.map((item) => {
          const { platform, display_name: name, account } = item;
          const step = steps[platform as SubscriptionKind];
          const note = step === "waiting" && wordsReady ? t("providers_page.login_waiting_terminal")
            : account.connected ? t("ide_side_panel.subscriptions.add.connected") : "";
          return (
            <ToolRow key={platform} platform={platform} name={name} note={note}
              busy={checking === platform || !!step}
              // A saved key can still be replaced; a login that is there needs nothing.
              disabled={!!checking || !!step || (!wordsReady && item.sign_in !== "guided") || (account.connected && item.sign_in !== "key")}
              onClick={() => void choose(platform, name, signInTo(item))} />
          );
        })}
      </ul>
      {installing && (
        <Suspense fallback={null}>
          <AgentInstallDialog agent={installing.platform} displayName={installing.name}
            onClose={(installed) => { setInstalling(null); if (installed) installing.next(); }} />
        </Suspense>
      )}
    </section>
  );
}

function ToolRow({ platform, name, note = "", busy, disabled, autoFocus = false, onClick }: {
  platform: string; name: string; note?: string; busy: boolean; disabled: boolean; autoFocus?: boolean; onClick: () => void;
}) {
  return (
    <li>
      <button type="button" autoFocus={autoFocus} data-testid={`subscription-add-${platform}`} disabled={disabled}
        className={`${ROW} h-full`} onClick={onClick}>
        <ToolMark platform={platform} label={name} />
        <span className="flex min-w-0 flex-1 flex-col leading-tight">
          <span className="truncate">{name}</span>
          {note && <span role="status" className="text-[11px] text-muted-foreground">{note}</span>}
        </span>
        {busy && <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin motion-reduce:animate-none" aria-hidden />}
      </button>
    </li>
  );
}

function BoxHeader({ platform, tool, children }: { platform: string; tool: string; children?: ReactNode }) {
  const t = useT();
  return (
    <header className="flex items-center gap-2">
      <ToolMark platform={platform} label={tool} />
      <h3 className="min-w-0 flex-1 truncate text-[12px] font-semibold text-foreground">
        {fill(t("ide_side_panel.subscriptions.add.connecting"), { tool })}
      </h3>
      {children}
    </header>
  );
}

/** A plan whose CLI runs on a saved key: the key is the sign-in. */
function KeyBox({ login, onClose }: { login: SingleLogin; onClose: () => void }) {
  const t = useT();
  return (
    <section data-testid="subscription-add-key" className="space-y-2 px-4 py-3">
      <BoxHeader platform={login.platform} tool={login.display_name}>
        <button type="button" aria-label={t("agent_accounts.cancel")} onClick={onClose}
          className={`shrink-0 rounded-md p-1 text-muted-foreground hover:text-foreground ${FOCUS}`}>
          <X className="h-3.5 w-3.5" aria-hidden />
        </button>
      </BoxHeader>
      <SettingsGroup>
        <KeyField slot={login.key_slot} present={login.account.connected} providerLabel={login.display_name}
          dashboardUrl={login.key_url} description={t("ide_side_panel.subscriptions.add.key_hint")}
          onChanged={() => {
            window.dispatchEvent(new CustomEvent(SUBSCRIPTION_CHANGED, { detail: { kind: login.platform } }));
            onClose();
          }} />
      </SettingsGroup>
    </section>
  );
}

function SeatLoginBox({ login }: { login: SeatLogin }) {
  const t = useT();
  return (
    <section data-testid="subscription-add-login" className="space-y-2 px-4 py-3">
      <BoxHeader platform={login.platform} tool={login.tool} />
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
