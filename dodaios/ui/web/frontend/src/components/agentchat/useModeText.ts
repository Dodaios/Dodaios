import { useCallback } from "react";
import { useLocaleChunk, useT } from "@/i18n";
import type { PermissionModeOption } from "@/lib/agentChatApi";

/**
 * What an access mode lets through, in the interface's language. The server words
 * every mode in English and names a translation for those in which nothing asks.
 */
export function useModeText(): (mode: Pick<PermissionModeOption, "description" | "text_key">) => string {
  const t = useT();
  useLocaleChunk("access_modes");
  return useCallback((mode) => {
    if (!mode.text_key) return mode.description;
    const key = `access_modes.${mode.text_key}`;
    const text = t(key);
    // Not loaded yet, or a mode this build has no words for.
    return text === key ? mode.description : text;
  }, [t]);
}
