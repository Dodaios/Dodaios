import { useState } from "react";
import { ClipboardPaste, Copy, ExternalLink, Loader2, X } from "lucide-react";

import { useT } from "@/i18n";
import { type LoginFlowState, submitLoginFlowCode } from "@/lib/agentAccountsApi";
import { robustCopy, robustPaste } from "@/lib/clipboard";
import { openExternalUrl } from "@/lib/openExternal";
import { useEventStore } from "@/store/events";
import { cn } from "@/lib/utils";

/**
 * The in-app sign-in surface: what used to require a raw console window.
 *
 * The link is DATA here, not a redirect — with several subscriptions the
 * default browser is usually signed in as the wrong account, so the user must
 * be able to copy the URL into a private window or another profile. The code
 * field replaces pasting into a TUI, which on Windows rendered late or not at
 * all and burned the single-use code.
 */
export function LoginFlowBox({
  flow,
  onFlow,
  onClose,
  onRetry,
  onFallback,
  className,
}: {
  flow: LoginFlowState;
  onFlow: (next: LoginFlowState) => void;
  onClose: () => void;
  onRetry: () => void;
  onFallback: () => void;
  className?: string;
}) {
  const t = useT();
  const pushToast = useEventStore((s) => s.pushToast);
  const [code, setCode] = useState("");
  const [sending, setSending] = useState(false);
  const failed = flow.status === "failed" || flow.status === "cancelled";

  async function copyUrl() {
    if (!flow.url) return;
    if (await robustCopy(flow.url)) {
      pushToast("success", t("agent_accounts.flow.copied"));
    } else {
      pushToast("error", t("agent_accounts.flow.copy_failed"));
    }
  }

  async function pasteCode() {
    const text = await robustPaste();
    if (text) setCode(text.trim());
  }

  async function submit() {
    const value = code.trim();
    if (!value || sending) return;
    setSending(true);
    try {
      onFlow(await submitLoginFlowCode(flow.flow_id, value));
      setCode("");
    } catch (e) {
      pushToast("error", (e as Error).message);
    } finally {
      setSending(false);
    }
  }

  return (
    <div
      data-testid={`login-flow-${flow.account_id}`}
      className={cn("ml-6 space-y-2 rounded-xl border border-border bg-background p-3", className)}
    >
      <div className="flex items-center gap-2">
        {!flow.finished && (
          <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-muted-foreground" />
        )}
        <span
          className={cn(
            "min-w-0 flex-1 break-words text-micro",
            failed ? "text-foreground" : "text-muted-foreground",
          )}
        >
          {flow.status === "starting"
            ? t("agent_accounts.flow.starting")
            : flow.status === "awaiting_input"
              ? t("agent_accounts.flow.waiting_browser")
              : flow.message || t("agent_accounts.flow.starting")}
        </span>
        <button
          type="button"
          onClick={onClose}
          aria-label={t("agent_accounts.flow.cancel")}
          title={t("agent_accounts.flow.cancel")}
          className="shrink-0 rounded-md p-1 text-muted-foreground hover:text-foreground"
        >
          <X className="h-3 w-3" />
        </button>
      </div>

      {flow.url && !failed && (
        <div className="space-y-1.5">
          <div className="flex items-center gap-1.5">
            <code
              data-testid="login-flow-url"
              className="min-w-0 flex-1 truncate rounded-md border border-border bg-background px-2 py-1 font-mono text-micro text-muted-foreground"
              title={flow.url}
            >
              {flow.url}
            </code>
            <button
              type="button"
              onClick={() => void copyUrl()}
              className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-border px-2 py-1 text-micro hover:border-border-strong"
            >
              <Copy className="h-3 w-3" />
              {t("agent_accounts.flow.copy")}
            </button>
            <button
              type="button"
              onClick={() => void openExternalUrl(flow.url!)}
              className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-border px-2 py-1 text-micro hover:border-border-strong"
            >
              <ExternalLink className="h-3 w-3" />
              {t("agent_accounts.flow.open")}
            </button>
          </div>
          <p className="text-micro text-muted-foreground">
            {t("agent_accounts.flow.link_hint")}
          </p>
        </div>
      )}

      {flow.code_expected && !flow.finished && (
        <div className="flex items-center gap-1.5">
          <input
            value={code}
            onChange={(e) => setCode(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") void submit();
            }}
            placeholder={t("agent_accounts.flow.code_placeholder")}
            aria-label={t("agent_accounts.flow.code_placeholder")}
            spellCheck={false}
            autoComplete="off"
            className="min-w-0 flex-1 rounded-lg border border-border bg-background px-2 py-1.5 font-mono text-xs"
          />
          <button
            type="button"
            onClick={() => void pasteCode()}
            aria-label={t("agent_accounts.flow.paste")}
            title={t("agent_accounts.flow.paste")}
            className="shrink-0 rounded-lg border border-border p-1.5 hover:border-border-strong"
          >
            <ClipboardPaste className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={() => void submit()}
            disabled={!code.trim() || sending}
            className="shrink-0 rounded-lg bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground disabled:opacity-50"
          >
            {t("agent_accounts.flow.submit")}
          </button>
        </div>
      )}

      {failed && (
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onRetry}
            className="rounded-lg bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground"
          >
            {t("agent_accounts.flow.retry")}
          </button>
          <button
            type="button"
            onClick={onFallback}
            className="rounded-lg border border-border px-3 py-1.5 text-xs hover:border-border-strong"
          >
            {t("agent_accounts.flow.fallback")}
          </button>
        </div>
      )}

      {flow.tail && !flow.finished && (
        <details className="text-micro text-muted-foreground">
          <summary className="cursor-pointer select-none">
            {t("agent_accounts.flow.show_cli")}
          </summary>
          <pre className="mt-1 max-h-32 overflow-y-auto whitespace-pre-wrap break-words rounded-md border border-border bg-background p-2">
            {flow.tail}
          </pre>
        </details>
      )}
    </div>
  );
}
