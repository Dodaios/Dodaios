import { loadDeferredLocalePartition, translate } from "@/i18n";
import { useEventStore } from "@/store/events";

/** Long enough to read a path and decide. */
const TTL_MS = 60_000;

/**
 * Passes the answer to a deletion through. When it names a file the app cannot read or
 * change, which may still hold a copy of the key, a toast says so and offers to delete it.
 * When it says that a store kept the key, a toast repeats that.
 */
export function warnUnreadableCopy<T>(answer: T, text: "copy" | "store" = "copy"): T {
  type Left = { unreadable_copy?: string | null; token_kept?: string | null };
  const { unreadable_copy: file, token_kept: kept } = (answer ?? {}) as Left;
  if (kept) useEventStore.getState().pushToast("warning", kept);
  if (file) void offerToDelete(file, text);
  return answer;
}

async function offerToDelete(file: string, text: "copy" | "store"): Promise<void> {
  // These words live with the settings', outside the startup strings.
  await loadDeferredLocalePartition("settings");
  const { pushToast } = useEventStore.getState();
  const words = translate(`settings_credential_file.${text}`).replace("{file}", () => file);
  pushToast("warning", words, {
    ttlMs: TTL_MS,
    action: {
      label: translate("settings_credential_file.delete"),
      onAction: async () => {
        const url = `/api/settings/unreadable-credentials?file=${encodeURIComponent(file)}`;
        const res = await fetch(url, { method: "DELETE" }).catch(() => null);
        const body = await res?.json().catch(() => null);
        if (res?.ok) warnUnreadableCopy(body);
        else pushToast("error", `${translate("common.delete_failed")}: ${body?.detail ?? file}`);
      },
    },
  });
}

/** After a refused save or deletion: names the credential file nobody can read, if that is why. */
export async function warnUnreadableStore(): Promise<void> {
  const res = await fetch("/api/settings/unreadable-credentials").catch(() => null);
  if (res?.ok) warnUnreadableCopy(await res.json(), "store");
}
