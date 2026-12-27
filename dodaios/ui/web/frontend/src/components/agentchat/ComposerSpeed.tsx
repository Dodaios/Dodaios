import * as Dialog from "@radix-ui/react-dialog";
import { Button } from "@/components/ui/button";
import { Zap } from "lucide-react";
import { useEffect, useState } from "react";

import { useAgentChat } from "@/components/agentchat/AgentChatStoreContext";
import { Combobox } from "@/components/ui/combobox";
import { useT } from "@/i18n";
import type { ModelSpeed } from "@/lib/curatedModel";
import type { ComposerDraft } from "@/store/agentChatDraft";

export function useSpeeds(enabled: boolean, draft: ComposerDraft, surface: string) {
  const { provider, model, accountId, computerId } = draft;
  const query = enabled && provider && model && !computerId
    ? new URLSearchParams({ provider, model, account_id: accountId ?? "", surface }).toString()
    : "";
  const [result, setResult] = useState<{ query: string; tiers: ModelSpeed[] }>();
  useEffect(() => {
    if (!query) {
      setResult(undefined);
      return;
    }
    let controller: AbortController;
    function refresh() {
      controller?.abort();
      controller = new AbortController();
      const { signal } = controller;
      void fetch(`/api/agent-chat/speeds?${query}`, { cache: "no-store", signal })
        .then(async (res) => res.ok ? res.json() : [])
        .then((rows) => {
          if (!signal.aborted) setResult({ query, tiers: Array.isArray(rows)
            ? rows.filter((row) => row?.id && ["extra", "allowance"].includes(row.cost)) : [] });
        })
        .catch(() => {
          // Unknown eligibility never grants a speed.
          if (!signal.aborted) setResult({ query, tiers: [] });
        });
    }
    refresh();
    window.addEventListener("focus", refresh);
    return () => {
      controller.abort();
      window.removeEventListener("focus", refresh);
    };
  }, [query]);
  return query && result?.query === query ? result.tiers : [];
}

/** Consent belongs to the displayed chat and offer. A refresh can revoke it. */
export function useSpeedConsent(
  tiers: ModelSpeed[],
  draft: ComposerDraft,
  onPick: (id: string) => void,
  sessionId?: string | null,
) {
  const t = useT();
  const scope = JSON.stringify([sessionId, draft.provider, draft.model, draft.accountId, draft.computerId]);
  const [pending, setPending] = useState<{ scope: string; tier: ModelSpeed } | null>(null);
  const tier = pending?.scope === scope
    ? tiers.find((row) => row.id === pending.tier.id && row.cost === pending.tier.cost)
    : undefined;
  useEffect(() => {
    if (pending && !tier) setPending(null);
  }, [pending, tier]);

  function request(id: string) {
    if (id === (draft.speed ?? "")) return;
    if (!id) {
      setPending(null);
      onPick("");
      return;
    }
    const option = tiers.find((row) => row.id === id);
    if (option?.cost === "extra" || option?.cost === "allowance") setPending({ scope, tier: option });
  }

  const extra = tier?.cost === "extra";
  const dialog = tier && (
    <Dialog.Root open onOpenChange={(open) => { if (!open) setPending(null); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[110] bg-background/65 backdrop-blur-sm" />
        <Dialog.Content
          className="fixed left-1/2 top-1/2 z-[111] w-[min(400px,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-border bg-popover p-5 text-popover-foreground shadow-2xl"
          onKeyDown={(event) => { if (event.key === "Enter") event.stopPropagation(); }}
        >
          <Dialog.Title className="flex items-center gap-2 text-base font-semibold">
            <Zap className="h-4 w-4 text-accent" aria-hidden />
            {tier.label}
            {extra && <span className="rounded-md bg-secondary px-2 py-1 text-xs font-medium">{t("agent_chat.speed_paid")}</span>}
          </Dialog.Title>
          <Dialog.Description className="mt-2 text-sm leading-relaxed text-muted-foreground">
            {t(extra ? "agent_chat.speed_extra" : "agent_chat.speed_usage")}
          </Dialog.Description>
          <div className="mt-5 flex flex-wrap justify-end gap-2">
            <Dialog.Close asChild>
              <Button type="button" variant="ghost" size="sm">{t("common.cancel")}</Button>
            </Dialog.Close>
            <Button type="button" size="sm" onClick={() => {
              setPending(null);
              onPick(tier.id);
            }}>
              {t(extra ? "agent_chat.speed_accept_paid" : "agent_chat.speed_enable").replace("{speed}", tier.label)}
            </Button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
  return { request, dialog };
}

export function ComposerSpeed() {
  const t = useT();
  const draft = useAgentChat((s) => s.draft);
  const surface = useAgentChat((s) => s.surface);
  const setDraft = useAgentChat((s) => s.setDraft);
  const enabled = useAgentChat((s) => Boolean(s.providerById(s.draft.provider)?.speed_picker));
  const tiers = useSpeeds(enabled, draft, surface);
  const sessionId = useAgentChat((s) => s.activeSessionId);
  const consent = useSpeedConsent(tiers, draft, (speed) => void setDraft({ speed }), sessionId);
  const selected = tiers.find((row) => row.id === draft.speed);
  if (!tiers.length && !draft.speed) return null;
  const off = t("agent_chat.speed_off");
  const picker = <Combobox
    testId="composer-speed"
    ariaLabel={t("agent_chat.speed_group")}
    triggerPrefix={<Zap aria-hidden className="h-3.5 w-3.5" />}
    triggerHint={false}
    iconOnly={!draft.speed}
    panelMinWidth={200}
    value={draft.speed || "standard"}
    fallbackLabel={draft.speed ? t("agent_chat.speed_unavailable") : off}
    groups={[{ id: "speed", label: t("agent_chat.speed_group"), options: [
      { value: "standard", label: off },
      ...tiers.map((row) => ({ value: row.id, label: row.label,
        badge: row.cost === "extra" ? t("agent_chat.speed_paid") : undefined })),
    ] }]}
    onChange={(value) => {
      consent.request(value === "standard" ? "" : value);
    }}
    className={`h-8 w-auto max-w-[108px] shrink-0 gap-1 rounded-lg bg-transparent px-1.5 py-0 text-xs hover:bg-secondary ${selected ? "text-accent" : "text-muted-foreground"}`}
  />;
  return <>{picker}{consent.dialog}</>;
}
