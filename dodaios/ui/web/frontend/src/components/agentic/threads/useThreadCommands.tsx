import { lazy, Suspense, useEffect, useMemo, useState, type RefObject } from "react";

import { ComposerTypeahead } from "@/components/agentchat/ComposerTypeahead";
import { useComposerTypeahead } from "@/components/agentchat/useComposerTypeahead";
import { parseRef } from "@/views/codeReview/api";
import { useT } from "@/i18n";
import type { ComposerDraft, ProviderOption } from "@/store/agentChat";

const ShipDialog = lazy(() => import("./ShipDialog"));

/** Only local actions can open a dialog. A project skill with the same name uses slash. */
export function useThreadCommands(
  box: RefObject<HTMLTextAreaElement | null>, anchor: RefObject<HTMLElement | null>,
  value: string, setValue: (next: string) => void, draft: ComposerDraft,
  providers: ProviderOption[], threadKey: string, sessionId: string | null,
) {
  const t = useT();
  const [ship, setShip] = useState<{ key: string; ref: string } | null>(null);
  useEffect(() => setShip(null), [threadKey]);
  const commands = useMemo(() => [{
    kind: "command", group: "ide", value: "ship", label: "ship", hint: t("ide_threads.ship.menu"),
    open: (before: string, after: string) => {
      const ref = !before.trim() && parseRef(after) ? after.trim() : "";
      setValue(ref ? "" : (before + after).trimStart());
      setShip({ key: threadKey, ref });
    },
  }], [threadKey, t, setValue]);
  const provider = providers.find((row) => row.id === draft.provider);
  const triggers = useMemo(() => provider?.typeahead?.filter((key) => key !== "$") ?? [], [provider]);
  const typeahead = useComposerTypeahead(box, value, setValue, {
    surface: "agent", provider: draft.provider, cwd: draft.cwd, triggers, commands,
  });

  function intercept(text: string) {
    const match = /^\$(\w+)(?:\s+([\s\S]*))?$/.exec(text.trim());
    const action = commands.find((entry) => entry.value === match?.[1].toLowerCase());
    if (!action) return false;
    action.open("", match?.[2] ?? "");
    return true;
  }

  const menu = <>
    {ship?.key === threadKey && <Suspense fallback={null}>
      <ShipDialog initial={ship.ref} sessionId={sessionId ?? undefined} providers={providers}
        close={() => { setShip(null); box.current?.focus(); }}
        draftFeedback={(text) => setValue([value, text].filter(Boolean).join("\n\n"))} />
    </Suspense>}
    <ComposerTypeahead anchorRef={anchor} open={typeahead.open} trigger={typeahead.token?.trigger ?? null}
      items={typeahead.items} loading={typeahead.loading} activeIndex={typeahead.activeIndex}
      onHover={typeahead.setActiveIndex} onPick={typeahead.pick} />
  </>;
  return { typeahead, triggers, intercept, menu };
}
