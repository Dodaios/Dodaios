import { MessageCircleQuestion } from "lucide-react";
import { useT } from "@/i18n";
import type { Warning } from "./seniorNoticeData";

export function PushbackCard({ warning }: { warning: Warning }) {
  const t = useT();
  const { reason, paths, conflicts } = warning;
  return (
    <section className="space-y-1.5 rounded-xl border border-border bg-card px-4 py-3">
      <h3 className="flex items-center gap-2 font-medium">
        <MessageCircleQuestion aria-hidden size={16} className="shrink-0 text-warning" />
        {t(`agentic_senior.before.${reason}`)}
      </h3>
      {paths.length > 0 && <p className="font-mono text-xs text-muted-foreground">{paths.join(" · ")}</p>}
      {conflicts.map(({ decision, evidence }) => (
        <details key={decision.id} className="rounded-md bg-muted/50 px-2.5 py-1.5">
          <summary className="cursor-pointer">{decision.rule}</summary>
          <p className="my-1 text-muted-foreground">{decision.reason}</p>
          {!!decision.paths.length && <p className="mb-1 text-xs">{t("agentic_senior.applies_to")} · <code>{decision.paths.join(", ")}</code></p>}
          <q>{evidence}</q>
          <p className="mt-1 font-mono text-xs text-muted-foreground">{decision.id} {decision.source_ev}</p>
        </details>
      ))}
      <p>{t(`agentic_senior.question.${reason}`)}</p>
    </section>
  );
}
