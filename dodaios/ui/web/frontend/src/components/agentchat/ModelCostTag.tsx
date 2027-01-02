import { cn } from "@/lib/utils";
import { costToneClass, type FormattedModelCost } from "@/lib/modelPresentation";

/** Compact right-aligned cost label for a chat model picker row. */
export function ModelCostTag({
  cost,
  className,
}: {
  cost: FormattedModelCost;
  className?: string;
}) {
  return (
    <span
      data-testid="model-cost-tag"
      title={cost.tooltip}
      className={cn(
        "shrink-0 font-mono text-micro font-normal tabular-nums",
        costToneClass(cost.tier),
        className,
      )}
    >
      {cost.label}
    </span>
  );
}
