import { useEffect, useMemo } from "react";

import type { ComboboxGroup } from "@/components/ui/combobox";
import type { CuratedModel } from "@/lib/agentChatApi";
import { effortLadder, modelDefaultEffort, snapEffort } from "@/lib/effortLadder";
import type { ProviderOption } from "@/store/agentChat";

export function useComposerEffort({
  provider,
  modelList,
  draftModel,
  draftEffort,
  setDraft,
  formatLabel,
  t,
}: {
  provider: ProviderOption | null;
  modelList: CuratedModel[];
  draftModel: string;
  draftEffort: string;
  setDraft: (patch: { effort: string }) => unknown;
  formatLabel: (level: string, t: (key: string) => string) => string;
  t: (key: string) => string;
}) {
  const effortLevels = useMemo<string[]>(
    () => effortLadder(provider, modelList, draftModel),
    [provider, modelList, draftModel],
  );

  const defaultEffort = useMemo(
    () => modelDefaultEffort(provider, modelList, draftModel),
    [provider, modelList, draftModel],
  );

  useEffect(() => {
    if (!provider || !effortLevels.some(Boolean)) return;
    const next = snapEffort(draftEffort, effortLevels, defaultEffort);
    if (next !== draftEffort) void setDraft({ effort: next });
  }, [provider, effortLevels, draftEffort, defaultEffort, setDraft]);

  const showEffort = Boolean(provider) && effortLevels.length > 1;

  const effortMenuGroups = useMemo<ComboboxGroup[]>(
    () => [
      {
        id: "effort",
        label: t("agent_chat.effort_heading"),
        options: effortLevels.map((lvl) => ({
          value: lvl,
          label: formatLabel(lvl, t),
          badge: lvl === defaultEffort ? t("agent_chat.default_badge") : undefined,
        })),
      },
    ],
    [effortLevels, defaultEffort, formatLabel, t],
  );

  return { effortLevels, showEffort, effortMenuGroups };
}
