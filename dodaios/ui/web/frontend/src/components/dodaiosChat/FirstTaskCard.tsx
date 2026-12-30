import { ArrowRight, FlaskConical } from "lucide-react";

import { showCodingThreads } from "@/components/agentic/threads/openCodingThread";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { useFirstSeatStore } from "@/store/firstSeat";
import { useIdeProjectsStore } from "@/store/ideProjects";

/**
 * Below the empty chat's input until the first project exists: one click opens
 * the sample project with its task already written, so setup, this and Send
 * are the three clicks to a first coding task. It never sends by itself.
 */
export function FirstTaskCard() {
  const t = useT();
  const ready = useFirstSeatStore((s) => s.state === "ready");
  const none = useIdeProjectsStore((s) => s.loaded && s.projects.length === 0);
  if (!ready || !none) return null;
  return (
    <div
      data-testid="first-task-card"
      className="dodaios-chat-column flex flex-wrap items-center gap-3 rounded-xl border border-border bg-card px-4 py-3"
    >
      <FlaskConical aria-hidden className="h-4 w-4 shrink-0 text-muted-foreground" />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-foreground">{t("first_task.title")}</p>
        <p className="mt-0.5 text-xs text-muted-foreground">{t("first_task.body")}</p>
      </div>
      <Button
        size="sm"
        variant="outline"
        data-testid="first-task-open"
        onClick={() => {
          useIdeProjectsStore.getState().openPlayground();
          showCodingThreads();
        }}
      >
        {t("first_task.open")}
        <ArrowRight aria-hidden />
      </Button>
    </div>
  );
}
