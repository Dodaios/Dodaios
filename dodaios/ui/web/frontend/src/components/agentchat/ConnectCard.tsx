import { memo, useEffect, useRef, useState } from "react";
import { fill, useT } from "@/i18n";
import { AgentChatApiError, declineAgentChatCredential, submitAgentChatCredential } from "@/lib/agentChatApi";
import { fetchAccounts, startAccountServiceConnect, type ApprovedAccount } from "@/lib/accountsApi";
import { requestExtensionsPanel } from "@/lib/customConnector";
import { openExternalUrl } from "@/lib/openExternal";
import { useServiceConnect } from "@/hooks/useServiceConnect";
import { useEventStore } from "@/store/events";
import { useAgentChat } from "./AgentChatStoreContext";
import { ChatPromptButton, ChatPromptCard } from "./ChatPromptCard";
import { ToolChoiceIcon } from "./ToolChoiceChips";
import type { CredentialState } from "./reduce";
import { serviceIconRow } from "./toolChoices";

/**
 * An agent asks the person to connect a plugin or CLI (dodaios/society/connect_tool.py).
 * Supports inline Sign in / Connect, Choose account (5 approved accounts),
 * Alternative options, and Cancel, with identity & capability verification
 * before single automatic resumption.
 */

const ACCOUNT_POLL_MS = 2_000;
const ACCOUNT_GIVE_UP_MS = 10 * 60_000;

export const ConnectCard = memo(function ConnectCard({ credential }: { credential: CredentialState }) {
  const t = useT();
  const sessionId = useAgentChat((s) => s.activeSessionId);
  const setActiveSection = useEventStore((s) => s.setActiveSection);
  const [resolved, setResolved] = useState<string | null>(null);
  const [selectedAccount, setSelectedAccount] = useState<string>(credential.accountEmail ?? "");
  const [drawer, setDrawer] = useState<"none" | "account" | "alternative">("none");
  const [accounts, setAccounts] = useState<ApprovedAccount[] | null>(null);
  const [loadingAccounts, setLoadingAccounts] = useState(false);
  const [accountPhase, setAccountPhase] = useState<
    | { kind: "idle" }
    | { kind: "waiting"; verifyUrl?: string; code?: string }
    | { kind: "failed"; message: string }
  >({ kind: "idle" });
  const reporting = useRef(false);
  const accountPollRef = useRef<() => void>(() => {});
  const status = resolved ?? credential.status;
  const label = credential.label;
  const tile = (
    <ToolChoiceIcon row={serviceIconRow(credential.kind === "plugin" ? "plugin" : "cli", credential.env, label)} size={24} />
  );

  useEffect(() => () => accountPollRef.current(), []);

  const { phase, setPhase, stop, connect } = useServiceConnect(
    { kind: credential.kind === "plugin" ? "plugin" : "cli", id: credential.env, label },
    () => report("connected", selectedAccount || undefined),
  );

  async function report(value: "connected" | "declined", accountEmail?: string) {
    if (reporting.current || !sessionId) return;
    reporting.current = true;
    try {
      const payload =
        value === "connected"
          ? accountEmail
            ? JSON.stringify({ status: "connected", account_email: accountEmail })
            : "connected"
          : "";
      const result =
        value === "connected"
          ? await submitAgentChatCredential(sessionId, credential.requestId, payload)
          : await declineAgentChatCredential(sessionId, credential.requestId);
      stop();
      accountPollRef.current();
      setResolved(result.status);
    } catch (err) {
      reporting.current = false;
      const closed = err instanceof AgentChatApiError && (err.status === 404 || err.status === 410);
      if (closed) setPhase({ kind: "failed", message: t("credential_card.expired") });
    }
  }

  async function ensureAccountsLoaded() {
    if (accounts !== null || loadingAccounts) return;
    setLoadingAccounts(true);
    try {
      const data = await fetchAccounts();
      setAccounts(data.accounts);
    } catch {
      setAccounts([]);
    } finally {
      setLoadingAccounts(false);
    }
  }

  async function connectForAccount(acct: ApprovedAccount) {
    accountPollRef.current();
    setSelectedAccount(acct.email);
    setDrawer("none");
    setAccountPhase({ kind: "waiting" });
    try {
      const res = await startAccountServiceConnect(acct.id, credential.env, true);
      if (res.open_url && !res.opened_by_server) await openExternalUrl(res.open_url);
      if (res.state?.status === "verified") {
        await report("connected", acct.email);
        return;
      }
      if (!res.ok && res.state?.status === "unsupported") {
        setAccountPhase({
          kind: "failed",
          message: res.state.last_error || fill(t("connect_card.failed"), { label }),
        });
        return;
      }
      if (!res.ok && res.error) {
        setAccountPhase({
          kind: "failed",
          message: res.error,
        });
        return;
      }
      setAccountPhase({
        kind: "waiting",
        verifyUrl: res.open_url ?? undefined,
        code: res.user_code ?? undefined,
      });
      let alive = true;
      const started = Date.now();
      let timer = 0;
      const tick = async () => {
        if (!alive) return;
        try {
          const data = await fetchAccounts();
          setAccounts(data.accounts);
          const cur = data.accounts.find((a) => a.id === acct.id);
          const svc = cur?.services?.[credential.env];
          if (svc?.status === "verified") {
            alive = false;
            await report("connected", acct.email);
            return;
          }
          if (svc?.identity_mismatch) {
            alive = false;
            setAccountPhase({
              kind: "failed",
              message: fill(t("connect_card.identity_mismatch"), {
                message: svc.mismatch_message || acct.email,
              }),
            });
            return;
          }
          if (svc?.status === "failed" || svc?.status === "expired") {
            alive = false;
            setAccountPhase({
              kind: "failed",
              message: svc.last_error || fill(t("connect_card.failed"), { label }),
            });
            return;
          }
        } catch {
          // Retry on next poll tick.
        }
        if (!alive) return;
        if (Date.now() - started > ACCOUNT_GIVE_UP_MS) {
          alive = false;
          setAccountPhase({ kind: "failed", message: t("connect_card.timeout") });
          return;
        }
        timer = window.setTimeout(() => void tick(), ACCOUNT_POLL_MS);
      };
      timer = window.setTimeout(() => void tick(), ACCOUNT_POLL_MS);
      accountPollRef.current = () => {
        alive = false;
        window.clearTimeout(timer);
      };
    } catch {
      setAccountPhase({ kind: "failed", message: fill(t("connect_card.failed"), { label }) });
    }
  }

  async function handlePrimaryConnect() {
    if (selectedAccount) {
      let list = accounts;
      if (!list) {
        try {
          const data = await fetchAccounts();
          list = data.accounts;
          setAccounts(list);
        } catch {
          list = null;
        }
      }
      const matched = list?.find((a) => a.email.toLowerCase() === selectedAccount.toLowerCase());
      if (matched && matched.services[credential.env]) {
        void connectForAccount(matched);
        return;
      }
    }
    connect();
  }

  if (status !== null) {
    const done = status === "saved";
    return (
      <ChatPromptCard
        testId="connect-card"
        tile={tile}
        title={fill(t("connect_card.title"), { label })}
        settled={{
          tone: done ? "success" : "muted",
          label: fill(t(done ? "connect_card.connected" : "connect_card.declined"), { label }),
        }}
      />
    );
  }

  const waiting = phase.kind === "waiting" || accountPhase.kind === "waiting";
  const failedMessage =
    accountPhase.kind === "failed"
      ? accountPhase.message
      : phase.kind === "failed"
        ? phase.message
        : null;
  const verifyUrl =
    (accountPhase.kind === "waiting" ? accountPhase.verifyUrl : undefined) ||
    (phase.kind === "waiting" ? phase.verifyUrl : undefined);
  const deviceCode =
    (accountPhase.kind === "waiting" ? accountPhase.code : undefined) ||
    (phase.kind === "waiting" ? phase.code : undefined);

  const subtitle = waiting
    ? deviceCode
      ? fill(t("connect_card.code"), { code: deviceCode })
      : t("connect_card.waiting")
    : failedMessage
      ? failedMessage
      : credential.taskContext?.progress ||
        credential.description ||
        (selectedAccount
          ? fill(t("connect_card.using_account"), { email: selectedAccount })
          : fill(t("connect_card.subtitle"), { agent: credential.asker || t("credential_card.fallback_agent") }));

  const verifiedAlternatives = (accounts ?? []).filter(
    (a) => a.services[credential.env]?.status === "verified" && a.email !== selectedAccount,
  );
  const toolName = credential.taskContext?.toolName;
  const progress = credential.taskContext?.progress;

  return (
    <div className="flex flex-col gap-1.5">
      <ChatPromptCard
        testId="connect-card"
        tile={tile}
        title={fill(t("connect_card.title"), { label })}
        subtitle={subtitle}
        action={
          <span className="flex shrink-0 items-center gap-1">
            <button
              type="button"
              data-testid="connect-card-cancel"
              onClick={() => void report("declined")}
              className="rounded-full px-2.5 py-1.5 text-xs text-muted-foreground hover:bg-muted"
            >
              {t("connect_card.cancel")}
            </button>
            <ChatPromptButton onClick={() => void handlePrimaryConnect()} disabled={waiting} testId="connect-card-connect">
              {waiting ? t("connect_card.connecting") : t("connect_card.connect")}
            </ChatPromptButton>
          </span>
        }
      />

      {(toolName || selectedAccount || (progress && progress !== subtitle)) && (
        <div
          data-testid="connect-card-task-context"
          className="ml-1 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground"
        >
          {toolName && (
            <span
              data-testid="connect-card-tool-name"
              className="rounded-md border border-border bg-secondary/50 px-1.5 py-0.5 font-mono text-[10px] text-foreground"
            >
              {toolName}
            </span>
          )}
          {selectedAccount && (
            <span data-testid="connect-card-account-email" className="truncate">
              {fill(t("connect_card.using_account"), { email: selectedAccount })}
            </span>
          )}
          {progress && progress !== subtitle && (
            <span data-testid="connect-card-progress" className="truncate">
              {progress}
            </span>
          )}
        </div>
      )}

      <div className="ml-1 flex flex-wrap items-center gap-2 text-xs">
        <button
          type="button"
          data-testid="connect-card-choose-account"
          onClick={() => {
            void ensureAccountsLoaded();
            setDrawer((cur) => (cur === "account" ? "none" : "account"));
          }}
          className="rounded-full border border-border px-2.5 py-1 text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
        >
          {t("connect_card.choose_account")}
        </button>
        <button
          type="button"
          data-testid="connect-card-alternative"
          onClick={() => {
            void ensureAccountsLoaded();
            setDrawer((cur) => (cur === "alternative" ? "none" : "alternative"));
          }}
          className="rounded-full border border-border px-2.5 py-1 text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
        >
          {t("connect_card.alternative")}
        </button>
        {waiting && verifyUrl ? (
          <button
            type="button"
            onClick={() => void openExternalUrl(verifyUrl)}
            className="text-muted-foreground underline-offset-2 hover:underline"
          >
            {t("connect_card.open_again")}
          </button>
        ) : null}
      </div>

      {drawer === "account" && (
        <div
          data-testid="connect-card-account-list"
          className="w-full max-w-md rounded-xl border border-border bg-card p-2.5 text-xs"
        >
          {loadingAccounts ? (
            <p className="text-muted-foreground">{t("connect_card.loading_accounts")}</p>
          ) : (
            <div className="flex flex-col gap-1">
              {(accounts ?? []).map((acct) => {
                const svc = acct.services[credential.env];
                const isVerified = svc?.status === "verified";
                return (
                  <button
                    key={acct.id}
                    type="button"
                    onClick={() => {
                      if (isVerified) {
                        void report("connected", acct.email);
                      } else {
                        void connectForAccount(acct);
                      }
                    }}
                    className="flex items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left hover:bg-secondary"
                  >
                    <span className="truncate font-medium text-foreground">{acct.email}</span>
                    <span className="shrink-0 text-[11px] text-muted-foreground">
                      {svc?.status_label ?? (isVerified ? "Verified" : "Not connected")}
                    </span>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      )}

      {drawer === "alternative" && (
        <div
          data-testid="connect-card-alternative-panel"
          className="w-full max-w-md space-y-2 rounded-xl border border-border bg-card p-2.5 text-xs"
        >
          {credential.taskContext?.alternativeHint ? (
            <p className="text-muted-foreground">{credential.taskContext.alternativeHint}</p>
          ) : null}
          {verifiedAlternatives.length > 0 ? (
            <div className="flex flex-col gap-1">
              {verifiedAlternatives.map((acct) => (
                <button
                  key={acct.id}
                  type="button"
                  onClick={() => void report("connected", acct.email)}
                  className="flex items-center justify-between rounded-lg bg-secondary/60 px-2.5 py-1.5 text-left hover:bg-secondary"
                >
                  <span className="truncate font-medium text-foreground">{acct.email}</span>
                  <span className="text-emerald-500">Verified</span>
                </button>
              ))}
            </div>
          ) : (
            <p className="text-muted-foreground">{t("connect_card.no_alternatives")}</p>
          )}
          <div className="flex items-center gap-2 pt-1">
            <button
              type="button"
              onClick={() => {
                requestExtensionsPanel("accounts");
                window.dispatchEvent(new CustomEvent("dodaios:open-extensions-panel", { detail: "accounts" }));
                setActiveSection("plugins");
              }}
              className="rounded-md border border-border px-2.5 py-1 text-foreground hover:bg-secondary"
            >
              {t("connect_card.open_setup")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
});
