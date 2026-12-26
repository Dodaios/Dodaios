import { useEffect, useState } from "react";
import { Clock3 } from "lucide-react";
import type { TurnItem } from "@/components/agentchat/reduce";
import { resetTimeLabel, turnErrorText } from "@/components/agentchat/turnError";
import { Button } from "@/components/ui/button";
import { fill, useT } from "@/i18n";
import { changeLimitResume } from "@/lib/limitResumeApi";

/** The longest a browser timer can wait; a weekly limit is further away. */
const MAX_TIMER_MS = 2 ** 31 - 1;

/**
 * Under a turn a usage limit ended: go on when the limit resets, without
 * coming back for it. What stands here is read from the thread's own events
 * (`limit_resume`), so every window shows the same wait.
 */
function LimitResume({ turn, sessionId }: { turn: TurnItem; sessionId: string }) {
  const t = useT();
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  const [now, setNow] = useState(Date.now);
  const resetsAt = turn.limitResetsAt ?? 0;
  const resumesAt = turn.resumesAt ?? 0;
  useEffect(() => {
    if (resetsAt <= now) return;
    const timer = window.setTimeout(() => setNow(Date.now()), Math.min(resetsAt - now + 1000, MAX_TIMER_MS));
    return () => window.clearTimeout(timer);
  }, [resetsAt, now]);
  if (!resetsAt && !resumesAt) return null;
  const time = (ms: number) => resetTimeLabel(new Date(ms).toISOString()) ?? "";

  const change = async (operation: "schedule" | "cancel") => {
    setPending(true);
    setFailed(false);
    try {
      await changeLimitResume(sessionId, turn.id, operation);
    } catch {
      setFailed(true);
    } finally {
      setPending(false);
    }
  };

  return <div data-testid="limit-resume" className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-sm text-muted-foreground">
    {resumesAt ? <>
      <span role="status" className="inline-flex items-center gap-1.5 tabular-nums text-foreground-secondary">
        <Clock3 aria-hidden className="h-4 w-4 shrink-0 text-accent" />
        {fill(t("thread_turn.limit_resume.scheduled"), { time: time(resumesAt) })}
      </span>
      <Button type="button" size="sm" variant="ghost" disabled={pending} onClick={() => void change("cancel")}>
        {t("thread_turn.limit_resume.cancel")}
      </Button>
    </> : <Button type="button" size="sm" variant="secondary" disabled={pending} onClick={() => void change("schedule")}>
      <Clock3 aria-hidden className="h-4 w-4" />
      {resetsAt > now ? fill(t("thread_turn.limit_resume.at"), { time: time(resetsAt) }) : t("thread_turn.limit_resume.now")}
    </Button>}
    {failed && <span role="alert" className="text-destructive">{t("thread_turn.limit_resume.failed")}</span>}
  </div>;
}

export function ErrorLine({ text }: { text: string }) {
  return <p role="alert" className="rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">{text}</p>;
}

/** Why a turn failed and, on the thread's newest turn, how it can go on. */
export function TurnFailed({ turn, sessionId, newest }: { turn: TurnItem; sessionId: string | null; newest: boolean }) {
  const t = useT();
  if (turn.status !== "error") return null;
  return <>
    {turn.error && <ErrorLine text={turnErrorText(turn.error, t) ?? turn.error} />}
    {newest && sessionId && !sessionId.startsWith("agent:") && <LimitResume turn={turn} sessionId={sessionId} />}
  </>;
}
