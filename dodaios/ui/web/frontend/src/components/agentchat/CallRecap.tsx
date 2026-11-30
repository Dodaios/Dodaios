import { useEffect, useState } from "react";
import { ChevronRight, Phone } from "lucide-react";

import { fetchSessionDetail } from "@/components/sessions/api";
import type { VoiceTurnRow } from "@/components/sessions/types";
import { callClock } from "@/lib/callClock";
import { useT } from "@/i18n";
import type { NoticeItem } from "./reduce";

export function CallRecap({ item }: { item: NoticeItem }) {
  const t = useT();
  const [expanded, setExpanded] = useState(false);
  const [turns, setTurns] = useState<VoiceTurnRow[] | null>(null);
  const [failed, setFailed] = useState(false);
  const id = String(item.data.call_id);
  // A closed app may have interrupted the writer. Replaying a pending event
  // must not leave the conversation saying it is still writing days later.
  const deadline = item.tsMs + 60000;
  const [expired, setExpired] = useState(() => Date.now() >= deadline);
  useEffect(() => {
    if (item.status !== "pending" || expired) return;
    const timer = window.setTimeout(() => setExpired(true), Math.max(0, deadline - Date.now()));
    return () => window.clearTimeout(timer);
  }, [deadline, expired, item.status]);
  useEffect(() => {
    if (!expanded || turns) return;
    let current = true;
    setFailed(false);
    void fetchSessionDetail(id).then(
      (detail) => { if (current) setTurns(detail.turns); },
      () => { if (current) setFailed(true); },
    );
    return () => { current = false; };
  }, [expanded, id, turns]);

  const pending = item.status === "pending" && !expired;
  const empty = item.status === "empty";
  const summary = pending ? t("home.call.summarizing") : empty ? t("home.call.no_words")
    : item.text || t("home.call.unavailable");
  return (
    <article data-message-id={item.id} data-testid="call-recap"
      className="ml-auto w-fit min-w-0 max-w-[min(100%,26rem)] rounded-2xl bg-yellow-100 px-4 py-3 text-yellow-950 dark:bg-yellow-900 dark:text-yellow-50">
      <button type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}
        className="flex w-full items-center gap-2 rounded text-left text-sm font-medium focus-visible:ring-2 focus-visible:ring-ring">
        <Phone aria-hidden size={15} className="rotate-[135deg]" />
        <span>{callClock(Number(item.data.duration_s) || 0)} · {t("home.call.ended")}</span>
        <ChevronRight size={16} aria-hidden className={expanded ? "ml-auto rotate-90" : "ml-auto"} />
      </button>
      <p role="status" className="mt-1.5 text-sm leading-relaxed [overflow-wrap:anywhere]">
        {item.status === "excerpt" && <span>{t("home.call.excerpt")} </span>}{summary}
      </p>
      {expanded && <div className="mt-3 max-h-56 overflow-y-auto border-t border-current/20 pt-2 text-sm [overflow-wrap:anywhere]">
        {turns ? turns.some((turn) => turn.user_text || turn.jarvis_text)
          ? turns.map((turn) => <div key={turn.id} className="space-y-1 py-1">
              {turn.user_text && <p><strong>{t("home.transcript_you")}</strong> · {turn.user_text}</p>}
              {turn.jarvis_text && <p>{turn.jarvis_text}</p>}
            </div>)
          : t("home.call.no_words") : failed ? t("home.call.transcript_unavailable") : t("common.loading")}
      </div>}
    </article>
  );
}
