/**
 * What a new agent runs on: the provider, how it pays (subscription, API key
 * or local), the login and the model. Only what is connected on this machine is
 * offered (`seatChoice.ts`). Every path of the New-agent dialog — blank, a
 * starter, an imported template — shares this one choice, so a starter works
 * on any provider exactly like a blank agent.
 */
import { useEffect, useMemo, useState } from "react";
import { ChevronDown, Loader2, RefreshCw } from "lucide-react";
import { BrandedSelect } from "@/components/ui/select";
import { AgentMark } from "@/components/agentic/AgentMark";
import { ProviderLogo } from "@/components/providers/ProviderLogo";
import { useT } from "@/i18n";
import { useAccessWays } from "@/lib/modelAccessWays";
import { useModelAccess, type ModelAccess } from "@/lib/modelAccess";
import { cn } from "@/lib/utils";
import { SandboxChoice } from "../card/AgentSandboxSection";
import { modelSeats } from "../chat/modelChoices";
import { useModelMenuData } from "../chat/useModelMenuData";
import { accountChoice, accountHint } from "./brainPicker";
import { AccessChoice } from "./AccessChoice";
import "../calmSheet.css";
import { accessModels, billedPerUse, defaultModel, pickableOption, providerChoices, type AccessOption, type ProviderChoice } from "./seatChoice";

/** A model list this long gets a search field. */
const SEARCH_FROM = 12;

/** What the create request carries for the seat; blanks keep the backend defaults. */
export interface SeatPick {
  executionEnvironment: "local" | "sandbox";
  provider?: string;
  model?: string;
  accountId?: string;
}

export function useCreateSeat() {
  const ways = useAccessWays();
  const [executionEnvironment, setExecutionEnvironment] = useState<"local" | "sandbox">("local");
  const [providerId, setProviderId] = useState("");
  const [access, rememberAccess] = useModelAccess();
  // The access picked in THIS dialog. A remembered one (from the chat's model
  // picker) never moves a fresh agent onto a seat billed per use.
  const [pickedAccess, setPickedAccess] = useState<Record<string, string>>({});
  const [model, setModel] = useState("");
  const [account, setAccount] = useState("");
  const [accountProvider, setAccountProvider] = useState("");
  // A stored catalog may be a startup fallback. Revalidate on this user gesture,
  // and scope subscription models to the login that will actually run the agent.
  const menu = useModelMenuData(null, undefined,
    account && accountProvider ? { [accountProvider]: account } : {}, { refreshOnMount: true });

  const accessKey = JSON.stringify(ways.data ?? {});
  const choices = useMemo(() => providerChoices(
    modelSeats(menu.options, Array.isArray(menu.providers) ? menu.providers : [], menu.live),
    JSON.parse(accessKey) as Record<string, string[]>,
  ), [menu.options, menu.providers, menu.live, accessKey]);

  // The person's picks stay while they are offered; a pick that disappears (a
  // key removed) falls back to the first one left.
  const chosen = choices.find((choice) => choice.id === providerId) ?? choices[0] ?? null;
  const option: AccessOption | null = chosen ? startingOption(chosen, pickedAccess[chosen.id], access[chosen.id]) : null;
  const models = accessModels(option);
  const accounts = accountChoice(option?.seat ?? null);
  const modelValue = models.some((entry) => entry.id === model) ? model : defaultModel(option);
  const accountValue = option?.seat.provider.id === accountProvider && accounts.some((entry) => entry.id === account) ? account : "";
  const seatKey = `${chosen?.id ?? ""}|${option?.kind ?? ""}|${accountValue}`;
  useEffect(() => {
    // Another provider or access: its own default model, not the last one's id.
    setModel("");
  }, [seatKey]);

  // An agent with nothing connected yet still starts: it takes the last chat
  // seat. While the seats are still being read, creating would leave the
  // provider to that seat, which may be billed per use; the ways of paying (a
  // plan or only a key) decide the default, so it waits for them too.
  const seatsPending = (!option && menu.loading) || ways.isLoading;
  const accountBlocked = Boolean(account && accountProvider === option?.seat.provider.id
    && (accountValue !== account || menu.loading || menu.failed));
  const selectedModelsFailed = Boolean(option && menu.modelErrors?.includes(option.seat.provider.id));
  const ready = !seatsPending && !accountBlocked && !selectedModelsFailed && (!option || models.length > 0);

  const pick: SeatPick = {
    executionEnvironment,
    provider: option?.seat.provider.id,
    model: option ? modelValue : undefined,
    accountId: option ? accountValue || option.accountId : undefined,
  };
  const modelLabel = models.find((entry) => entry.id === modelValue)?.label || modelValue || option?.seat.provider.label || "";

  return {
    ways, menu, choices, chosen, option, models, accounts, modelValue, accountValue,
    executionEnvironment, ready, seatsPending, accountBlocked, selectedModelsFailed, pick, modelLabel,
    setProvider: (next: string) => { setProviderId(next); setAccount(""); },
    setAccess: (kind: string) => {
      if (chosen) {
        setPickedAccess((known) => ({ ...known, [chosen.id]: kind }));
        rememberAccess(chosen.id, kind as ModelAccess);
      }
      setAccount("");
    },
    setAccount: (next: string) => { if (option) setAccountProvider(option.seat.provider.id); setAccount(next); setModel(""); },
    setModel,
    setExecutionEnvironment,
  };
}

export type CreateSeat = ReturnType<typeof useCreateSeat>;

/**
 * The access a fresh agent starts on: the one picked in this dialog, else a
 * remembered one unless it bills per use while a plan or a local model is
 * there, else the cheapest (`pickableOption`). Blank, starter and template
 * agents all start here, so each gets the same cost-safe default.
 */
export function startingOption(choice: ProviderChoice, picked?: string, remembered?: string): AccessOption | null {
  if (picked) return pickableOption(choice, picked);
  const cheapest = pickableOption(choice);
  const recalled = remembered ? pickableOption(choice, remembered) : null;
  if (recalled && cheapest && billedPerUse(recalled) && !billedPerUse(cheapest)) return cheapest;
  return recalled ?? cheapest;
}

/** The sentence that explains how the picked access pays. */
function accessHint(t: (key: string) => string, option: AccessOption): string {
  return t(`society.create_agent.access_hint_${option.kind}`);
}

/** The full choice: provider, access, login and model. */
export function SeatFields({ seat, disabled }: { seat: CreateSeat; disabled: boolean }) {
  const t = useT();
  const { chosen, option, choices, menu, ways, models, accounts } = seat;
  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <span className="cs-label">{t("society.create_agent.provider_label")}</span>
        {chosen ? (
          <BrandedSelect
            value={chosen.id}
            onValueChange={seat.setProvider}
            ariaLabel={t("society.create_agent.provider_label")}
            disabled={disabled}
            testId="create-agent-provider"
            options={choices.map((choice) => ({
              value: choice.id,
              label: choice.label,
              // A coding CLI wears its own mark: a letter in a box is not a logo.
              icon: choice.mark
                ? <AgentMark agent={choice.mark} label={choice.label} logoUrl={choice.logoUrl} variant="plain" size="sm" />
                : <ProviderLogo providerId={choice.logo} label={choice.label} size="sm" />,
            }))}
          />
        ) : (
          <p className="cs-hint">
            {menu.loading
              ? t("society.create.catalog_loading")
              : t("society.create_agent.no_provider_jarvis")}
          </p>
        )}
      </div>

      {chosen ? (
        <AccessChoice
          options={chosen.options}
          value={option?.kind ?? ""}
          hint={option ? accessHint(t, option) : ""}
          warn={billedPerUse(option)}
          disabled={disabled}
          onChange={seat.setAccess}
        />
      ) : null}

      <SandboxChoice value={seat.executionEnvironment} onChange={seat.setExecutionEnvironment} disabled={disabled} />
      {chosen && option && accounts.length ? (
        <div className="flex flex-col gap-2">
          <span className="cs-label">{t("society.create_agent.account_label")}</span>
          <BrandedSelect
            value={seat.accountValue}
            onValueChange={seat.setAccount}
            ariaLabel={t("society.create_agent.account_label")}
            disabled={disabled}
            testId="create-agent-account"
            options={[
              { value: "", label: t("society.create_agent.active_account") },
              ...accounts.map((entry) => ({ value: entry.id, label: entry.label, hint: accountHint(entry) })),
            ]}
          />
        </div>
      ) : null}

      {chosen && option ? (
        <div className="flex flex-col gap-2">
          <div className="flex items-center justify-between gap-2">
            <span className="cs-label">{t("society.create_agent.model_label")}</span>
            <button type="button" disabled={disabled || menu.refreshing} onClick={() => void Promise.all([menu.refresh(), ways.refetch()])}
              aria-label={t("society.chat.model_refresh")} title={t("society.chat.model_refresh")}
              className="inline-flex size-7 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50">
              {menu.refreshing ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> : <RefreshCw className="h-3.5 w-3.5" aria-hidden />}
            </button>
          </div>
          <BrandedSelect
            value={seat.modelValue}
            onValueChange={seat.setModel}
            ariaLabel={t("society.create_agent.model_label")}
            placeholder={t("agent_chat.no_models")}
            disabled={disabled || seat.accountBlocked || models.length === 0}
            testId="create-agent-model"
            searchPlaceholder={models.length >= SEARCH_FROM ? t("society.create_agent.model_search") : undefined}
            options={models.map((entry) => ({
              value: entry.id,
              label: entry.label || entry.id || option.seat.provider.label,
            }))}
          />
          <p className="cs-hint">{t("society.create_agent.model_hint")}</p>
          {menu.refreshing ? <p role="status" className="cs-hint">{t("society.chat.models_loading")}</p> : null}
          {menu.refreshFailed || seat.selectedModelsFailed ? <p role="alert" className="cs-hint" data-tone="error">{t("society.chat.model_load_failed")}</p> : null}
        </div>
      ) : null}
    </div>
  );
}

/**
 * The seat as one quiet line — "Runs on OpenAI · GPT-5.5 · API key" — that
 * opens into the full choice. The starter and import paths lead with the
 * job; the seat is already right for most people and one click away.
 */
export function SeatSummary({ seat, disabled }: { seat: CreateSeat; disabled: boolean }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const { chosen, option } = seat;
  const parts = [
    chosen?.label,
    option ? seat.modelLabel : null,
    option ? t(`society.create.kind_${option.kind}`) : null,
  ].filter(Boolean);
  // Still reading the seats: not a missing choice, just a moment.
  const blocked = !seat.ready && !seat.seatsPending;
  return (
    <section className="cs-card" data-testid="create-agent-seat-summary">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        disabled={disabled}
        className="cs-row"
      >
        <span className="min-w-0 flex-1">
          <span className="cs-row-detail">{t("agent_create.seat.runs_on")}</span>
          <span className={cn("block truncate text-[14px]", blocked ? "text-warning" : "text-foreground")}>
            {seat.seatsPending ? t("society.create.catalog_loading") : blocked ? t("agent_create.seat.needs_choice") : parts.join(" · ")}
          </span>
        </span>
        <span className="cs-row-end flex items-center gap-1">
          {t(open ? "agent_create.seat.hide" : "agent_create.seat.change")}
          <ChevronDown className={cn("size-3.5 transition-transform duration-200 motion-reduce:transition-none", open && "rotate-180")} aria-hidden />
        </span>
      </button>
      {billedPerUse(option) && option ? (
        // Billed per use: said in plain sight, not only behind "Change".
        <p className="cs-hint px-3 pb-2.5" data-tone="warn" data-testid="create-agent-seat-cost">
          {accessHint(t, option)}
        </p>
      ) : null}
      {open || blocked ? (
        <div className="px-3 pb-4 pt-3">
          <SeatFields seat={seat} disabled={disabled} />
        </div>
      ) : null}
    </section>
  );
}
