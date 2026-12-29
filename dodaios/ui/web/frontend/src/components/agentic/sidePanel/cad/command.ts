import { useEffect, useMemo } from "react";
import { create } from "zustand";
import { useT } from "@/i18n";
import { useIdeSidePanelStore } from "@/store/ideSidePanel";
import type { ThreadChatStore } from "../../threads/threadModel";

export const useCadTarget = create<{ chat?: ThreadChatStore; key?: string }>(() => ({}));

export function cadRequest(text: string): string | undefined {
  const match = /^\$3d(?:\s+([\s\S]*))?$/i.exec(text.trim());
  if (!match) return undefined;
  if (!match[1]) return "";
  return `${match[1]}

[Dodaios 3D]
Return the complete parametric design in millimeters as a fenced partdown block. Use only Open Partdown 2 syntax. No shell commands, external assets or scripts. For edits return the full updated source. Example:
\`\`\`partdown
partdown 2
part "Plate" {
  param width: length = 60 in 30..120 "Width"
  sketch base on xy {
    outline = rect(size: [width,40])
  }
  plate = extrude(base, 6)
  bore = hole(plate.top, at: [0,0], d: 8)
}
\`\`\`
For an assembly use separate fenced blocks headed partdown main.asm, partdown base.part etc. Put the assembly first. Reference parts with use base = part("base.part") and place base at [0,0,0].`;
}

export function useCadCommand(chat: ThreadChatStore, key: string, visible: boolean) {
  const t = useT();
  useEffect(() => {
    if (visible) useCadTarget.setState({ chat, key });
    return () => {
      if (useCadTarget.getState().chat === chat && useCadTarget.getState().key === key)
        useCadTarget.setState({ chat: undefined, key: undefined });
    };
  }, [chat, key, visible]);
  return useMemo(() => {
    function open() {
      useCadTarget.setState({ chat, key });
      useIdeSidePanelStore.getState().openTab("3d");
    }
    return {
      value: "3d", kind: "command", group: "jarvis", label: "3D", hint: t("ide_side_panel.cad.hint"), open,
      prepare(text: string) {
        const result = cadRequest(text);
        if (result === undefined) return text;
        open();
        return result || null;
      },
    };
  }, [chat, key, t]);
}
