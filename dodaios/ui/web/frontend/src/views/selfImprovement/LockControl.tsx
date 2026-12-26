/**
 * The person's third control on the Self-improvement page: lock a change so the
 * assistant leaves it alone. What is locked stays as it is: the assistant does
 * not change it and does not take it back by itself; the person still can.
 * Only a setting, the way coding agents are steered and a value of Folio's rules
 * can be locked, so a note the assistant wrote for itself never gets a control
 * (the backend says `lockable`). No toast and no sound: the page refetches and shows the lock.
 */
import { Loader2, Lock } from "lucide-react";
import { fill, useT } from "@/i18n";
import { FOLIO_POLICY_SURFACE, type LockEntry, type PolicyFacts } from "@/lib/selfImprovementApi";
import { relativeTime } from "../selfBuild/shared";
import { folioTitle } from "./folioRules";
import { policyWhere } from "./policy";
import { paramTitle } from "./words";

const ROW_BUTTON =
  "inline-flex h-7 items-center gap-1.5 rounded-md border border-border-strong px-2.5 text-sm font-medium text-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50";
const SHEET_BUTTON =
  "inline-flex h-8 items-center gap-1.5 rounded-md border border-border-strong px-3 text-sm font-medium text-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50";

/** What a lock control needs from the page. */
export interface LockHandle {
  locked: boolean;
  /** A lock request is running: every lock control waits. */
  busy: boolean;
  /** What the change is called, for screen readers. */
  name: string;
  onToggle: () => void;
}

/** Lock or Unlock, next to Undo. */
export function LockButton({
  lock,
  testId,
  size = "row",
}: {
  lock: LockHandle;
  testId: string;
  size?: "row" | "sheet";
}) {
  const t = useT();
  return (
    <button
      type="button"
      data-testid={testId}
      disabled={lock.busy}
      title={t("self_improvement.locks.effect")}
      aria-label={fill(t(lock.locked ? "self_improvement.locks.unlock_named" : "self_improvement.locks.lock_named"), {
        lock: lock.name,
      })}
      onClick={(event) => {
        event.stopPropagation();
        lock.onToggle();
      }}
      className={size === "row" ? ROW_BUTTON : SHEET_BUTTON}
    >
      {lock.busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />}
      {t(lock.locked ? "self_improvement.locks.unlock" : "self_improvement.locks.lock")}
    </button>
  );
}

/** A small lock icon; its text is for screen readers. */
export function LockMark() {
  const t = useT();
  return (
    <span data-testid="si-locked-mark" className="ml-1.5 inline-flex align-middle text-muted-foreground">
      <Lock className="h-3 w-3" aria-hidden />
      <span className="sr-only">{t("self_improvement.locks.locked_label")}</span>
    </span>
  );
}

/** A lock in the page's plain words: the setting's title, or how coding agents are steered in a cell. */
export function lockTitle(t: (key: string) => string, lock: LockEntry): string {
  if (lock.policy) {
    const facts: PolicyFacts = { ...lock.policy, slot: "", kinds: [], lines: [], claim: null };
    return fill(t("self_improvement.locks.policy"), { where: policyWhere(t, facts) });
  }
  if (lock.surface === FOLIO_POLICY_SURFACE) return folioTitle(t, lock.target, lock.doc);
  return paramTitle(t, lock.target, lock.doc);
}

/** One row of "Locked by you": it stays listed when its change was undone, so it can be lifted. */
export function LockedRow({
  lock,
  busy,
  locale,
  onUnlock,
}: {
  lock: LockEntry;
  busy: boolean;
  locale: string;
  onUnlock: () => void;
}) {
  const t = useT();
  const title = lockTitle(t, lock);
  return (
    <li
      data-testid="si-lock-row"
      data-surface={lock.surface}
      data-target={lock.target}
      className="flex items-center gap-4 px-4 py-3.5"
    >
      <div className="min-w-0 flex-1">
        <p className="whitespace-normal text-[15px] leading-snug text-foreground-strong">{title}</p>
        <p className="mt-0.5 text-sm text-muted-foreground">
          {fill(t("self_improvement.locks.since"), { when: relativeTime(lock.set_ms, locale) })}
          {!lock.exists && (
            <>
              {" · "}
              <span data-testid="si-lock-gone">{t("self_improvement.locks.gone")}</span>
            </>
          )}
        </p>
      </div>
      <LockButton
        lock={{ locked: true, busy, name: title, onToggle: onUnlock }}
        testId="si-unlock"
      />
    </li>
  );
}
