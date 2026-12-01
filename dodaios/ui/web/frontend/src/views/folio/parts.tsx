/**
 * The small pieces every part of the Folio page is built from: a section with
 * its title and count, a field label, the line an empty section shows, the
 * line a failed action shows beside its control, and a text link.
 *
 * All of them use the app's own tokens and type steps, so the page reads like
 * every other page of the app in both themes.
 */
import type { ButtonHTMLAttributes, ReactNode } from "react";
import { cn } from "@/lib/utils";

/** The count beside a section title or on a project tab. */
export function Count({ n, strong = false, ...rest }: { n: number; strong?: boolean } & React.HTMLAttributes<HTMLSpanElement>) {
  return (
    <span
      {...rest}
      className={cn(
        "inline-flex h-5 min-w-5 items-center justify-center rounded-md px-1.5 text-xs font-medium tabular-nums",
        strong ? "bg-accent text-accent-foreground" : "bg-secondary text-muted-foreground",
      )}
    >
      {n}
    </span>
  );
}

export function Section({
  id,
  testid,
  title,
  count = 0,
  actions,
  children,
}: {
  /** The id of the heading; the overview strip scrolls to it. */
  id: string;
  testid: string;
  title: string;
  count?: number;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section data-testid={testid} aria-labelledby={id} className="flex scroll-mt-4 flex-col gap-3">
      <div className="flex min-h-8 flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <h3 id={id} className="flex items-center gap-2 text-lg font-semibold text-foreground-strong">
          {title}
          {count > 0 && <Count n={count} />}
        </h3>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
      {children}
    </section>
  );
}

/** The quiet name above a value: "Why", "Tests", "Journal". */
export function Label({ children, className }: { children: ReactNode; className?: string }) {
  return <p className={cn("text-sm font-medium text-muted-foreground", className)}>{children}</p>;
}

/** What a section says while it holds nothing. */
export function Empty({ children, ...rest }: { children: ReactNode } & React.HTMLAttributes<HTMLParagraphElement>) {
  return (
    <p {...rest} className="rounded-lg border border-border px-4 py-3 text-base text-muted-foreground">
      {children}
    </p>
  );
}

/** A failed action, said beside its control. */
export function ErrorLine({ children, className, ...rest }: { children: ReactNode } & React.HTMLAttributes<HTMLParagraphElement>) {
  return (
    <p role="alert" {...rest} className={cn("text-sm text-destructive", className)}>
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
        "inline-flex items-center gap-1 rounded-sm text-sm font-medium text-accent underline-offset-4 hover:underline",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50 [&>svg]:h-3.5 [&>svg]:w-3.5 [&>svg]:shrink-0",
        className,
      )}
    />
  );
}

/** The same look for a real link out of the app. */
export const TEXT_LINK =
  "inline-flex items-center gap-1 rounded-sm text-sm font-medium text-accent underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring [&>svg]:h-3.5 [&>svg]:w-3.5 [&>svg]:shrink-0";

/** One object on the page: a proposal, a run, a form. */
export const CARD = "rounded-lg border border-border bg-card";
