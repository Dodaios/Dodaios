import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import {
  CheckCircle2, ChevronRight, CircleDashed, CircleMinus, UserCheck, UserRound, UserRoundX, XCircle,
} from "lucide-react";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { useRunLocale } from "@/components/runs/format";
import { agoLabel } from "@/components/agentic/sidePanel/git/gitBadges";
import type { Note } from "@/views/codeReview/api";
import type { CheckStatus } from "./pullRequestModel";

export function usePrText() {
  const t = useT();
  return (key: string, vars?: Record<string, string | number>) => {
    const text = t("ide_pr." + key);
    return vars ? fill(text, vars) : text;
  };
}

export function useAgo() {
  const lang = useRunLocale();
  const t = useT();
  return (iso: string) => {
    const at = Date.parse(iso);
    return Number.isFinite(at) ? agoLabel(at / 1000, lang, t) : "";
  };
}

/** Only GitHub's own avatar host is drawn; anything else falls back to the initial. */
const AVATAR = /^https:\/\/(?:avatars\.githubusercontent\.com|github\.com)\//;

export function Avatar({ actor, size = 16, className }: { actor: Note["author"] | { login: string; avatarUrl?: string }; size?: number; className?: string }) {
  const [failed, setFailed] = useState(false);
  const login = actor?.login ?? "?";
  const url = actor?.avatarUrl && AVATAR.test(actor.avatarUrl) && !failed ? actor.avatarUrl : "";
  const box: CSSProperties = { width: size, height: size };
  return url
    ? <img src={url} alt="" style={box} referrerPolicy="no-referrer" onError={() => setFailed(true)}
      className={cn("shrink-0 rounded-full bg-secondary object-cover", className)} />
    : <span aria-hidden style={{ ...box, fontSize: size * 0.55 }}
      className={cn("inline-flex shrink-0 items-center justify-center rounded-full bg-secondary font-medium uppercase text-muted-foreground", className)}>
      {login.charAt(0)}
    </span>;
}

/** A floating menu or panel that closes on Escape or a click outside it. */
export function usePopover() {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (event: PointerEvent) => { if (!box.current?.contains(event.target as Node)) setOpen(false); };
    const key = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", away, true);
    window.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("pointerdown", away, true);
      window.removeEventListener("keydown", key);
    };
  }, [open]);
  return { open, setOpen, box };
}

export const POPUP = "z-30 rounded-lg border border-border bg-popover p-1 text-popover-foreground shadow-float";
export const GHOST_XS =
  "inline-flex h-6 shrink-0 items-center gap-1 rounded-md px-1.5 text-xs text-muted-foreground transition-colors " +
  "hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50";
export const ICON_XS =
  "inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors " +
  "hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50";

const CHECK_LOOK: Record<CheckStatus, { icon: typeof CheckCircle2; tone: string }> = {
  success: { icon: CheckCircle2, tone: "text-success" },
  failure: { icon: XCircle, tone: "text-destructive" },
  action: { icon: CircleDashed, tone: "text-warning" },
  pending: { icon: CircleDashed, tone: "text-warning motion-safe:animate-spin" },
  skipped: { icon: CircleMinus, tone: "text-muted-foreground" },
};

export function CheckIcon({ status, className }: { status: CheckStatus; className?: string }) {
  const look = CHECK_LOOK[status];
  return <look.icon aria-hidden className={cn("h-3.5 w-3.5 shrink-0", look.tone, className)} />;
}

const DECISION = {
  APPROVED: { icon: UserCheck, tone: "text-success" },
  CHANGES_REQUESTED: { icon: UserRoundX, tone: "text-amber-600/90 dark:text-amber-400/80" },
  REVIEW_REQUIRED: { icon: UserRound, tone: "text-muted-foreground/60" },
} as const;

/** GitHub's review decision as a glyph, with its name beside it when `labeled`. */
export function DecisionGlyph({ decision, labeled = false }: { decision: string; labeled?: boolean }) {
  const t = usePrText();
  const look = DECISION[decision as keyof typeof DECISION];
  if (!look) return null;
  return <span className="inline-flex shrink-0 items-center gap-1" title={labeled ? undefined : t(`decision.${decision}`)}>
    <look.icon aria-hidden className={cn("h-3.5 w-3.5", look.tone)} />
    <span className={labeled ? "text-xs text-muted-foreground" : "sr-only"}>{t(`decision.${decision}`)}</span>
  </span>;
}

/** A label tinted with its own GitHub colour. */
export function LabelChip({ name, color, children }: { name: string; color?: string; children?: ReactNode }) {
  const hex = color && /^[0-9a-f]{6}$/i.test(color) ? `#${color}` : "";
  const style = hex ? {
    backgroundColor: `color-mix(in srgb, ${hex} 12%, transparent)`,
    color: `color-mix(in srgb, ${hex} 45%, hsl(var(--foreground)))`,
  } : undefined;
  return <span data-testid="pr-label" style={style}
    className={cn("inline-flex h-[18px] min-w-0 max-w-48 items-center gap-1 rounded px-1.5 text-xs", !hex && "bg-secondary text-secondary-foreground")}>
    <span className="truncate">{name}</span>{children}
  </span>;
}

export function MetaRow({ icon, label, children }: { icon: ReactNode; label: string; children: ReactNode }) {
  return <div className="grid min-h-6 min-w-0 grid-cols-[6rem_minmax(0,1fr)] items-center gap-2 text-xs">
    <span className="flex items-center gap-1.5 text-muted-foreground [&>svg]:h-3.5 [&>svg]:w-3.5">{icon}{label}</span>
    <span className="min-w-0 text-foreground">{children}</span>
  </div>;
}

/** A section of the Summary: a quiet heading that folds it, sticking while its body scrolls. */
export function Section({ title, open, toggle, actions, children, testId }: {
  title: string; open: boolean; toggle: () => void; actions?: ReactNode; children: ReactNode; testId: string;
}) {
  return <section data-testid={testId} aria-label={title}>
    <div className="sticky top-0 z-10 flex w-full items-center bg-background pr-4">
      <button type="button" aria-expanded={open} onClick={toggle}
        className="flex min-w-0 flex-1 items-center gap-1.5 px-4 py-3 text-left text-xs font-medium text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring">
        <span>{title}</span>
        <ChevronRight aria-hidden className={cn("h-3.5 w-3.5 text-muted-foreground/60 transition-transform", open && "rotate-90")} />
      </button>
      {actions}
    </div>
    {open && <div className="px-4 pb-4">{children}</div>}
  </section>;
}

/** A row of mutually exclusive choices on a quiet track, the selected one lifted. */
export function Segmented<T extends string>({ value, options, onChange, label, testId }: {
  value: T; options: { value: T; label: string }[]; onChange: (value: T) => void; label: string; testId?: string;
}) {
  return <div role="tablist" aria-label={label} className="flex w-fit shrink-0 flex-wrap gap-0.5 rounded-lg bg-secondary/60 p-0.5">
    {options.map((option) => <button key={option.value} type="button" role="tab" aria-selected={value === option.value}
      data-testid={testId ? `${testId}-${option.value}` : undefined} onClick={() => onChange(option.value)}
      className={cn("h-6 min-w-0 rounded-md px-2.5 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        value === option.value ? "bg-background text-foreground shadow-sm dark:bg-secondary" : "text-muted-foreground hover:bg-background/55 hover:text-foreground")}>
      {option.label}
    </button>)}
  </div>;
}
