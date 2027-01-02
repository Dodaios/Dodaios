/**
 * The small pieces the Folio page is built from.
 *
 * The page is a list and a reading pane, so most of these are for the pane:
 * a block with a plain heading and text at reading size, the line a failed
 * action shows beside its control, and a text link. No piece draws a box
 * around text; boxes are kept for code, fields and the diff.
 */
import type { ButtonHTMLAttributes, ReactNode } from "react";
import { cn } from "@/lib/utils";

/** An icon in the tone of what it says: a row's state, or the state line of a detail. */
export function tone(node: ReactNode, ink: string): ReactNode {
  return <span className={cn("shrink-0 [&>svg]:h-4 [&>svg]:w-4", ink)}>{node}</span>;
}

/** A count beside a group label or a project tab. */
export function Count({ n, strong = false, ...rest }: { n: number; strong?: boolean } & React.HTMLAttributes<HTMLSpanElement>) {
  return (
    <span
      {...rest}
      className={cn(
        "inline-flex h-5 min-w-5 items-center justify-center rounded-full px-1.5 text-xs font-medium tabular-nums",
        strong ? "bg-accent text-accent-foreground" : "text-muted-foreground",
      )}
    >
      {n}
    </span>
  );
}

/**
 * One part of the reading pane: a heading at title size and its content at
 * reading size. `tone="warning"` marks the critic's objection with a rule on
 * the left instead of a box.
 */
export function Block({
  title,
  tone,
  children,
  testid,
  ...rest
}: {
  title?: ReactNode;
  tone?: "warning";
  children: ReactNode;
  testid?: string;
} & Omit<React.HTMLAttributes<HTMLElement>, "title">) {
  return (
    <section
      {...rest}
      data-testid={testid}
      className={cn("flex flex-col gap-1.5", tone === "warning" && "border-l-2 border-warning pl-4")}
    >
      {title && (
        <h3 className={cn("text-title font-semibold", tone === "warning" ? "text-warning" : "text-foreground-strong")}>
          {title}
        </h3>
      )}
      <div className="text-reading text-foreground-secondary">{children}</div>
    </section>
  );
}

/** A failed action, said beside its control. */
export function ErrorLine({ children, className, ...rest }: { children: ReactNode } & React.HTMLAttributes<HTMLParagraphElement>) {
  return (
    <p role="alert" {...rest} className={cn("text-body text-destructive", className)}>
      {children}
    </p>
  );
}

/** A link written as text: opens a fold, a thread or a page elsewhere. */
export function TextLink({ className, type = "button", ...rest }: ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      type={type}
      {...rest}
      className={cn(
        "inline-flex items-center gap-1 rounded-sm text-body font-medium text-accent underline-offset-4 hover:underline",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 [&>svg]:h-4 [&>svg]:w-4 [&>svg]:shrink-0",
        className,
      )}
    />
  );
}

/** The same look for a real link out of the app. */
export const TEXT_LINK =
  "inline-flex items-center gap-1 rounded-sm text-body font-medium text-accent underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring [&>svg]:h-4 [&>svg]:w-4 [&>svg]:shrink-0";

/** Code and orders: the one place a box is right. */
export const CODE_BOX = "rounded-lg border border-border bg-card px-4 py-3 font-mono text-sm text-foreground-secondary";

/** Facts joined into one quiet line: "Fix · small change · 3 hours ago". */
export function joinFacts(parts: readonly (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" · ");
}

/**
 * The head of the reading pane: one quiet line of facts, the title at page
 * size, and the item's actions right under it, so the decision is the first
 * thing after the name.
 */
export function DetailHead({
  facts,
  title,
  children,
}: {
  facts?: string;
  title: ReactNode;
  /** The actions, and anything said about them. */
  children?: ReactNode;
}) {
  return (
    <header className="flex flex-col gap-2">
      {facts && <p className="text-meta text-muted-foreground">{facts}</p>}
      <h2 className="text-page font-semibold text-foreground-strong">{title}</h2>
      {children && <div className="mt-2 flex flex-col gap-2">{children}</div>}
    </header>
  );
}

/** The page's one column: the list and every detail share its measure. */
export const COLUMN = "mx-auto w-full max-w-[800px] px-6";

/** A detail in that column: generous space between its parts. */
export const PANE = `${COLUMN} flex flex-col gap-8 py-6 [container-type:inline-size]`;
