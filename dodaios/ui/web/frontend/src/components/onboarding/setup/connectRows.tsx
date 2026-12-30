/** The setup window's rows for a coding CLI without a managed sign-in, and the parts all rows share. */
import { Check, ChevronRight, Copy, Terminal } from "lucide-react";
import { useState } from "react";
import { AgentMark } from "@/components/agentic/AgentMark";
import { ApiKeyForm } from "@/components/ApiKeyForm";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { CliVersion } from "./cliAccounts";
import { cliState, type CliState, type DiscoveredCli } from "./connectDetection";

export function ReadyMark() {
  const t = useT();
  return (
    <span className="inline-flex items-center gap-1.5 text-xs font-medium text-success">
      <Check aria-hidden className="h-3.5 w-3.5" />
      {t("first_run.connect.ready")}
    </span>
  );
}

export function KeyToggle({ open, saved, onClick, testId }: { saved: boolean; open: boolean; onClick: () => void; testId: string }) {
  const t = useT();
  return (
    <Button size="sm" variant="ghost" onClick={onClick} aria-expanded={open} data-testid={testId} className="text-muted-foreground">
      {t(saved ? "first_run.connect.manage_key" : "first_run.connect.api_key")}
      <ChevronRight aria-hidden className={cn("transition-transform", open && "rotate-90")} />
    </Button>
  );
}

export function CommandPanel({
  text,
  command,
  onCheckAgain,
  testId,
}: {
  text: string;
  command: string;
  /** Left out where a new check could not tell more. */
  onCheckAgain?: () => void;
  testId: string;
}) {
  const t = useT();
  return (
    <div className="space-y-2 border-t border-border/70 px-4 py-3 pl-12" data-testid={testId}>
      <p className="text-xs text-muted-foreground">{text}</p>
      <CommandBlock command={command} />
      {onCheckAgain && (
        <Button size="sm" variant="ghost" onClick={onCheckAgain}>
          {t("first_run.connect.check_again")}
        </Button>
      )}
    </div>
  );
}

function CommandBlock({ command }: { command: string }) {
  const t = useT();
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(command);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // No clipboard access: the command stays selectable on screen.
    }
  }
  return (
    <div className="flex items-center justify-between gap-3 rounded-lg border border-border bg-secondary px-3 py-2 font-mono text-xs">
      <span className="min-w-0 select-all truncate">
        <span className="mr-2 text-muted-foreground">$</span>
        {command}
      </span>
      <button
        type="button"
        onClick={() => void copy()}
        aria-label={t("first_run.connect.copy")}
        className="shrink-0 rounded p-1 text-muted-foreground transition-colors hover:bg-surface-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {copied ? <Check aria-hidden className="h-3.5 w-3.5" /> : <Copy aria-hidden className="h-3.5 w-3.5" />}
      </button>
    </div>
  );
}

function cliDetail(cli: DiscoveredCli, state: CliState, t: (key: string) => string): string {
  if (state === "ready") return t(cli.keySlot ? "first_run.connect.key_saved" : "first_run.connect.signed_in");
  if (state === "not_installed") return t("first_run.connect.cli_not_installed");
  if (cli.keySlot) return t("first_run.connect.cli_needs_key");
  return t(state === "needs_login" ? "first_run.connect.not_signed_in" : "first_run.connect.cli_unverified");
}

/**
 * Any coding CLI from the agent registry without a managed sign-in row. How it
 * signs in comes from the registry: an API key of its own, or a command.
 */
export function DiscoveredCliRow({
  cli,
  version,
  selected,
  onSelect,
  onCheckAgain,
}: {
  cli: DiscoveredCli;
  version?: string;
  /** The person chose it although its login cannot be checked. */
  selected: boolean;
  onSelect: () => void;
  onCheckAgain: () => void;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const state = cliState(cli);
  const missing = state === "not_installed";
  const command = missing ? cli.installCommand : cli.loginCommand;
  const toggle = () => setOpen((o) => !o);

  return (
    <div className="rounded-lg border border-border bg-popover" data-testid={`setup-cli-${cli.agent}`} data-state={state}>
      <div className="flex flex-wrap items-center gap-3 px-4 py-3">
        <AgentMark agent={cli.agent} label={cli.label} logoUrl={cli.logoUrl} variant="plain" size="md" />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-foreground">
            {cli.label}
            <CliVersion version={version} />
          </p>
          <p className="mt-0.5 truncate text-xs text-muted-foreground">{cliDetail(cli, state, t)}</p>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {!missing && cli.keySlot ? (
            <KeyToggle saved={state === "ready"} open={open} onClick={toggle} testId={`setup-cli-${cli.agent}-key`} />
          ) : state !== "ready" && command ? (
            <Button
              size="sm"
              variant="ghost"
              onClick={toggle}
              aria-expanded={open}
              data-testid={`setup-cli-${cli.agent}-${missing ? "install" : "login"}-toggle`}
              className="text-muted-foreground"
            >
              <Terminal aria-hidden className="h-3.5 w-3.5" />
              {t(missing ? "first_run.connect.install_helper" : "first_run.connect.sign_in_installed")}
            </Button>
          ) : null}
          {state === "ready" && <ReadyMark />}
          {state === "unverified" && (
            <Button size="sm" variant="outline" aria-pressed={selected} onClick={onSelect} data-testid={`setup-cli-${cli.agent}-use`}>
              {t(selected ? "first_run.connect.selected" : "first_run.connect.use_it")}
            </Button>
          )}
        </div>
      </div>
      {open && !missing && cli.keySlot ? (
        <div className="border-t border-border px-4 pb-4 pt-3" data-testid={`setup-cli-${cli.agent}-key-panel`}>
          <ApiKeyForm secretKey={cli.keySlot} dashboardUrl={null} configured={state === "ready"} onChanged={onCheckAgain} />
        </div>
      ) : open && state !== "ready" && command ? (
        <CommandPanel
          text={t(missing ? "first_run.connect.install_first" : "first_run.connect.sign_in_first")}
          command={command}
          onCheckAgain={state === "unverified" ? undefined : onCheckAgain}
          testId={`setup-cli-${cli.agent}-${missing ? "install" : "login"}`}
        />
      ) : null}
    </div>
  );
}
