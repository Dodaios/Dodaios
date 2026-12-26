/**
 * Google Colab: set it up, sign in, see the units left and stop machines.
 * Reading the status asks Google and takes seconds, so it happens when the
 * page opens and on demand; only a running install is polled.
 */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Loader2, RefreshCw } from "lucide-react";
import { LoginFlowBox } from "@/components/AgentAccountsPanel";
import { Button } from "@/components/ui/button";
import { fill, useT } from "@/i18n";
import { cancelLoginFlow, getLoginFlow, type LoginFlowState } from "@/lib/agentAccountsApi";
import { colabApi, type ColabMachine, type ColabStatus } from "@/lib/colabApi";
import { openExternalUrl } from "@/lib/openExternal";
import { useRunLocale } from "@/components/runs/format";
import { SettingsNote, SettingsRow } from "@/views/settings/SettingsLayout";

export const COLAB_KEY = ["colab"] as const;
const WEBSITE = "https://colab.research.google.com/";

export function useColab() {
  return useQuery({
    queryKey: COLAB_KEY,
    queryFn: colabApi.status,
    staleTime: 60_000,
    retry: false,
    refetchOnWindowFocus: false,
    refetchInterval: (query) => (query.state.data?.state === "installing" ? 2_000 : false),
  });
}

export function ColabRow() {
  const t = useT();
  const locale = useRunLocale();
  const queryClient = useQueryClient();
  const { data, error, isFetching, refetch } = useColab();
  const [flow, setFlow] = useState<LoginFlowState | null>(null);
  const [failure, setFailure] = useState("");
  const [busy, setBusy] = useState(false);
  const [signedIn, setSignedIn] = useState(false);

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setFailure("");
    try {
      await action();
    } catch (cause) {
      setFailure((cause as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const install = () => run(async () => {
    await colabApi.install();
    queryClient.setQueryData<ColabStatus>(COLAB_KEY, {
      state: "installing", balance: null, hourly: null, machines: null,
    });
  });
  const signIn = () => run(async () => setFlow(await colabApi.startLogin()));

  useEffect(() => {
    if (!flow || flow.finished) return;
    const timer = window.setTimeout(async () => {
      try {
        const next = await getLoginFlow(flow.flow_id);
        if (next.status !== "success") {
          setFlow(next);
          return;
        }
        setFlow(null);
        setSignedIn(true);
        void colabApi.recheck().catch(() => undefined); // the CLI list re-reads it later anyway
        await refetch();
      } catch {
        // The flow is gone (the server restarted): start again.
        setFlow(null);
      }
    }, 1_200);
    return () => window.clearTimeout(timer);
  }, [flow, refetch]);

  const state = error ? "error" : data?.state;
  const units = (value: number) => value.toLocaleString(locale, { maximumFractionDigits: 1 });

  const control =
    state === undefined || state === "installing" ? (
      <span role="status" className="flex items-center gap-2 text-xs text-muted-foreground">
        <Loader2 aria-hidden className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
        {t(state ? "subscriptions.colab.installing" : "subscriptions.colab.loading")}
      </span>
    ) : state === "not_installed" || state === "install_failed" ? (
      <Button size="sm" disabled={busy} onClick={() => void install()}>
        {t(state === "not_installed" ? "subscriptions.colab.set_up" : "subscriptions.colab.retry")}
      </Button>
    ) : state === "signed_out" ? (
      !flow && (
        <Button size="sm" disabled={busy || isFetching} onClick={() => void signIn()}>
          {t("subscriptions.colab.sign_in")}
        </Button>
      )
    ) : state === "unsupported" ? (
      <Button size="sm" variant="outline" onClick={() => void openExternalUrl(WEBSITE)}>
        {t("subscriptions.open")}
      </Button>
    ) : (
      <Button
        size="sm"
        variant="outline"
        disabled={isFetching}
        aria-label={t("subscriptions.colab.refresh")}
        onClick={() => void refetch()}
      >
        <RefreshCw aria-hidden className={isFetching ? "animate-spin motion-reduce:animate-none" : undefined} />
        {t("subscriptions.colab.refresh")}
      </Button>
    );

  const noKeyring = signedIn && state === "signed_out" && !isFetching;
  const problem =
    failure ||
    (state === "error" ? t("subscriptions.colab.error") : "") ||
    (state === "install_failed" ? t("subscriptions.colab.install_failed") : "") ||
    (noKeyring ? t("subscriptions.colab.no_keyring") : "");

  return (
    <SettingsRow
      testId="benefit-colab"
      title={
        <>
          Google Colab <span className="font-normal text-muted-foreground">· Pro, Ultra</span>
        </>
      }
      description={t("subscriptions.colab.body")}
      control={control}
    >
      {state === "unsupported" && <SettingsNote>{t("subscriptions.colab.unsupported")}</SettingsNote>}
      {problem && (
        <SettingsNote tone="warning">
          <p role="alert">{problem}</p>
        </SettingsNote>
      )}
      {flow && (
        <LoginFlowBox
          flow={flow}
          onFlow={setFlow}
          onClose={() => {
            // The server ends an abandoned sign-in by itself after a while.
            if (!flow.finished) void cancelLoginFlow(flow.flow_id).catch(() => undefined);
            setFlow(null);
          }}
          onRetry={() => void signIn()}
          onFallback={() => void run(async () => {
            const opened = await colabApi.loginInTerminal();
            if (!opened.ok) throw new Error(opened.error ?? t("subscriptions.colab.error"));
            setFlow(null);
          })}
        />
      )}
      {state === "ready" && data && data.balance !== null && (
        <>
          <p data-testid="colab-units" className="text-[12.5px] text-foreground">
            {fill(t("subscriptions.colab.units"), { units: units(data.balance) })}
            {data.hourly ? ` · ${fill(t("subscriptions.colab.hourly"), { units: units(data.hourly) })}` : ""}
          </p>
          {data.machines === null ? (
            <p className="text-[12.5px] text-warning">{t("subscriptions.colab.machines_unknown")}</p>
          ) : data.machines.length === 0 ? (
            <p className="text-[12.5px] text-muted-foreground">{t("subscriptions.colab.no_machines")}</p>
          ) : (
            <ul className="space-y-1.5">
              {data.machines.map((machine) => (
                <MachineLine
                  key={machine.endpoint}
                  machine={machine}
                  onStop={() => run(async () => {
                    await colabApi.stop(machine.endpoint);
                    await refetch();
                  })}
                />
              ))}
            </ul>
          )}
        </>
      )}
    </SettingsRow>
  );
}

function MachineLine({ machine, onStop }: { machine: ColabMachine; onStop: () => Promise<void> }) {
  const t = useT();
  const [asking, setAsking] = useState(false);
  const [stopping, setStopping] = useState(false);
  const name = machine.name === "?" ? t("subscriptions.colab.unnamed") : machine.name;
  return (
    <li
      data-testid="colab-machine"
      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border/80 px-3 py-2 text-[12.5px]"
    >
      <span className="min-w-0 truncate" title={machine.endpoint}>
        <span className="font-medium text-foreground">{name}</span>{" "}
        <span className="text-muted-foreground">{machine.hardware}</span>
      </span>
      {asking ? (
        <span className="flex flex-wrap items-center gap-2">
          <span className="text-muted-foreground">{t("subscriptions.colab.stop_question")}</span>
          <Button size="sm" variant="ghost" disabled={stopping} onClick={() => setAsking(false)}>
            {t("common.cancel")}
          </Button>
          <Button
            size="sm"
            variant="destructive"
            disabled={stopping}
            onClick={() => {
              setStopping(true);
              void onStop().finally(() => {
                setStopping(false);
                setAsking(false);
              });
            }}
          >
            {stopping && <Loader2 aria-hidden className="animate-spin motion-reduce:animate-none" />}
            {t("subscriptions.colab.stop")}
          </Button>
        </span>
      ) : (
        <Button
          size="sm"
          variant="outline"
          aria-label={`${t("subscriptions.colab.stop")}: ${name}`}
          onClick={() => setAsking(true)}
        >
          {t("subscriptions.colab.stop")}
        </Button>
      )}
    </li>
  );
}
