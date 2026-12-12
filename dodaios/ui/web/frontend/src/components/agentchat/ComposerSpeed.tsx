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

export function acceptSpeed(tier: ModelSpeed | undefined, t: (key: string) => string) {
  return tier && window.confirm(`${tier.label} · ${t(tier.cost === "extra" ? "agent_chat.speed_extra" : "agent_chat.speed_usage")}`);
}

export function ComposerSpeed() {
  const t = useT();
  const draft = useAgentChat((s) => s.draft);
  const surface = useAgentChat((s) => s.surface);
  const setDraft = useAgentChat((s) => s.setDraft);
  const enabled = useAgentChat((s) => Boolean(s.providerById(s.draft.provider)?.speed_picker));
  const tiers = useSpeeds(enabled, draft, surface);
  const selected = tiers.find((row) => row.id === draft.speed);
  if (!tiers.length && !draft.speed) return null;
  const off = t("agent_chat.speed_off");
  return <Combobox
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
      if (value === "standard") void setDraft({ speed: "" });
      else if (acceptSpeed(tiers.find((row) => row.id === value), t)) void setDraft({ speed: value });
    }}
    className={`h-8 w-auto max-w-[108px] shrink-0 gap-1 rounded-lg bg-transparent px-1.5 py-0 text-xs hover:bg-secondary ${selected ? "text-accent" : "text-muted-foreground"}`}
  />;
}
