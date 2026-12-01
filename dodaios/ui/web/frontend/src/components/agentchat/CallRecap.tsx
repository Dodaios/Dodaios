import { lazy, Suspense, useEffect, useState } from "react";
import { ChevronRight, Phone } from "lucide-react";

import { hasEmbeddedDesktopBridge } from "@/lib/embeddedDesktop";
import * as Dialog from "@radix-ui/react-dialog";
import { callClock } from "@/lib/callClock";
import { useT } from "@/i18n";
import type { NoticeItem } from "./reduce";

const CallTranscriptWindow = lazy(() => import("@/views/CallTranscriptWindow"));

export function CallRecap({ item }: { item: NoticeItem }) {
  const t = useT();
  const [fallback, setFallback] = useState(false);
  const id = String(item.data.call_id);
  async function openWindow() {
    try {
      const response = await fetch("/api/window/detach", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ view: "call-transcript", call_id: id }),
      });
      if (response.ok && (await response.json()).ok) return;
    } catch {
      // A disconnected native shell can still show the reader inside this window.
    }
    setFallback(true);
  }
  // A closed app may have interrupted the writer. Replaying a pending event
  // must not leave the conversation saying it is still writing days later.
  const deadline = item.tsMs + 60000;
  const [expired, setExpired] = useState(() => Date.now() >= deadline);
  useEffect(() => {
    if (item.status !== "pending" || expired) return;
    const timer = window.setTimeout(() => setExpired(true), Math.max(0, deadline - Date.now()));
    return () => window.clearTimeout(timer);
  }, [deadline, expired, item.status]);
  const pending = item.status === "pending" && !expired;
  const empty = item.status === "empty";
  const summary = pending ? t("home.call.summarizing") : empty ? t("home.call.no_words")
    : item.text || t("home.call.unavailable");
  return (
    <article data-message-id={item.id} data-testid="call-recap"
      className="ml-auto w-fit min-w-0 max-w-[min(100%,26rem)] rounded-2xl bg-yellow-100 px-4 py-3 text-yellow-950 dark:bg-yellow-900 dark:text-yellow-50">
      <a href={`/?view=call-transcript&solo=1&call=${encodeURIComponent(id)}`} target="_blank" rel="noopener"
        onClick={(event) => {
          if (hasEmbeddedDesktopBridge()) { event.preventDefault(); void openWindow(); }
        }}
        className="block w-full rounded text-left focus-visible:ring-2 focus-visible:ring-ring">
        <span className="flex items-center gap-2 text-sm font-medium">
          <Phone aria-hidden size={15} className="rotate-[135deg]" />
          <span>{callClock(Number(item.data.duration_s) || 0)} · {t("home.call.ended")}</span>
          <ChevronRight size={16} aria-hidden className="ml-auto" />
        </span>
        <span role="status" className="mt-1.5 block text-sm leading-relaxed [overflow-wrap:anywhere]">
          {item.status === "excerpt" && <span>{t("home.call.excerpt")} </span>}{summary}
        </span>
      </a>
      {fallback && <Dialog.Root open onOpenChange={setFallback}><Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-scrim/50" />
        <Dialog.Content aria-describedby={undefined} className="fixed inset-[5%] z-50 mx-auto max-w-4xl overflow-hidden rounded-xl bg-background"><Dialog.Title className="sr-only">{t("transcription.transcript")}</Dialog.Title>
          <Dialog.Close className="absolute right-4 top-4 text-sm">{t("common.close")}</Dialog.Close>
          <Suspense fallback={null}><CallTranscriptWindow callId={id} /></Suspense>
        </Dialog.Content></Dialog.Portal>
      </Dialog.Root>}
    </article>
  );
}
