/**
 * The quiet menu at the right of the title: the four places the assistant
 * learns in, each with its state in a word and the loop's own one button. A
 * loop that could not be read says so here.
 */
import { useEffect, useId, useRef, useState } from "react";
import { Loader2, SlidersHorizontal } from "lucide-react";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import type { BookAction, LoopHead } from "@/lib/learningBookApi";
import { controlWord, loopName, loopStateWord } from "./words";

export function LoopsMenu({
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
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const panelId = useId();

  useEffect(() => {
    if (!open) return;
    const away = (event: PointerEvent) => {
      if (root.current && !root.current.contains(event.target as Node)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setOpen(false);
      root.current?.querySelector<HTMLButtonElement>("[data-testid=lb-loops-toggle]")?.focus();
    };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", away);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  return (
    <div ref={root} className="relative shrink-0">
      <button
        type="button"
        data-testid="lb-loops-toggle"
        aria-label={t("learning_book.loops.title")}
        title={t("learning_book.loops.title")}
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((was) => !was)}
        className={cn(
          "inline-flex h-8 w-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
          open && "bg-secondary text-foreground",
        )}
      >
        <SlidersHorizontal aria-hidden className="h-4 w-4" strokeWidth={1.75} />
      </button>
      {open && (
        <div
          id={panelId}
          data-testid="lb-loops"
          className="absolute right-0 top-full z-20 mt-2 w-[min(340px,calc(100vw-2rem))] rounded-lg bg-popover p-1.5 text-popover-foreground shadow-float"
        >
          <p className="px-2.5 pb-1 pt-1.5 text-meta text-muted-foreground">{t("learning_book.loops.title")}</p>
          <ul>
            {loops.map((head) => {
              const name = loopName(t, head.loop);
              const id = `loop:${head.loop}`;
              return (
                <li
                  key={head.loop}
                  data-testid="lb-loop"
                  data-loop={head.loop}
                  data-state={head.state}
                  className="flex items-center gap-3 px-2.5 py-1.5"
                >
                  <div className="min-w-0 flex-1">
                    <button
                      type="button"
                      data-testid="lb-loop-open"
                      onClick={() => onOpen(head)}
                      aria-label={fill(t("learning_book.entry.open"), { loop: name })}
                      className="block max-w-full truncate rounded-sm text-left text-body text-foreground hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    >
                      {name}
                    </button>
                    <p data-testid="lb-loop-state" className="truncate text-meta text-muted-foreground">
                      {loopStateWord(t, head)}
                    </p>
                  </div>
                  {head.control && (
                    <button
                      type="button"
                      data-testid="lb-loop-control"
                      disabled={busyId !== null}
                      aria-label={fill(t("learning_book.action.named"), { action: controlWord(t, head), what: name })}
                      onClick={() => head.control && onAction(id, head.control)}
                      className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md border border-border-strong px-2.5 text-sm font-medium text-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      {busyId === id && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />}
                      {controlWord(t, head)}
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}
