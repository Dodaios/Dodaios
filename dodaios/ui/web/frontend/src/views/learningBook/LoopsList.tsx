/**
 * The head of the learning book: the four places the assistant learns in, each
 * with its state in words and the loop's own one button. A loop that could not
 * be read says so here, so the person knows whose entries are missing.
 */
import { Loader2 } from "lucide-react";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import type { BookAction, LoopHead } from "@/lib/learningBookApi";
import { controlWord, loopAbout, loopName, loopStateBody, loopStateWord } from "./words";

const TONE: Record<string, string> = {
  running: "bg-success",
  paused: "bg-warning",
  stopped: "bg-warning",
  unreadable: "bg-destructive",
};

export function LoopsList({
  loops,
  busyId,
  onOpen,
  onAction,
}: {
  loops: LoopHead[];
  /** The loop whose button is working, as `loop:<name>`. */
  busyId: string | null;
  onOpen: (head: LoopHead) => void;
  onAction: (id: string, action: BookAction) => void;
}) {
  const t = useT();
  return (
    <section aria-labelledby="lb-loops-title" className="mt-8" data-testid="lb-loops">
      <h2 id="lb-loops-title" className="mb-2.5 px-1 text-body font-medium text-foreground">
        {t("learning_book.loops.title")}
      </h2>
      <ul className="divide-y divide-border overflow-hidden rounded-md border border-border bg-card">
        {loops.map((head) => {
          const name = loopName(t, head.loop);
          const id = `loop:${head.loop}`;
          const busy = busyId === id;
          const body = loopStateBody(t, head) || loopAbout(t, head.loop);
          const resumes = head.control?.body?.paused === false;
          return (
            <li
              key={head.loop}
              data-testid="lb-loop"
              data-loop={head.loop}
              data-state={head.state}
              className="flex items-center gap-4 px-4 py-3"
            >
              <span aria-hidden className={cn("h-2 w-2 shrink-0 rounded-[1px]", TONE[head.state] ?? "bg-warning")} />
              <div className="min-w-0 flex-1">
                <p className="flex flex-wrap items-baseline gap-x-2 text-body">
                  <button
                    type="button"
                    data-testid="lb-loop-open"
                    onClick={() => onOpen(head)}
                    aria-label={fill(t("learning_book.entry.open"), { loop: name })}
                    className="rounded-sm font-medium text-foreground-strong hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    {name}
                  </button>
                  <span
                    data-testid="lb-loop-state"
                    className={cn(head.readable ? "text-foreground" : "text-destructive")}
                  >
                    {loopStateWord(t, head)}
                  </span>
                </p>
                {body && <p className="mt-0.5 text-meta text-muted-foreground">{body}</p>}
              </div>
              {head.control && (
                <button
                  type="button"
                  data-testid="lb-loop-control"
                  disabled={busyId !== null}
                  aria-label={fill(t("learning_book.action.named"), { action: controlWord(t, head), what: name })}
                  onClick={() => head.control && onAction(id, head.control)}
                  className={cn(
                    "inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md px-2.5 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50",
                    resumes
                      ? "bg-primary text-primary-foreground hover:bg-primary/90"
                      : "border border-border-strong text-foreground hover:bg-secondary",
                  )}
                >
                  {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />}
                  {controlWord(t, head)}
                </button>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
