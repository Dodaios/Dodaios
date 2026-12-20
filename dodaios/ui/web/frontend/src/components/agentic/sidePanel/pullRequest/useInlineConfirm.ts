import { useEffect, useState } from "react";

/** How long an armed button waits for its second click. */
export const CONFIRM_MS = 3000;

/**
 * Two clicks for a decision that cannot be taken back: the first arms the
 * button ("Confirm merge?"), the second carries it out. Escape, a click on
 * anything else, leaving the button or three seconds disarm it.
 */
export function useInlineConfirm(scope: string) {
  const [armed, setArmed] = useState<{ scope: string; action: string } | null>(null);
  const current = armed?.scope === scope ? armed.action : null;
  useEffect(() => {
    if (!current) return;
    const disarm = () => setArmed(null);
    const timer = window.setTimeout(disarm, CONFIRM_MS);
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") disarm(); };
    window.addEventListener("keydown", onKey);
    window.addEventListener("blur", disarm);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("blur", disarm);
    };
  }, [current]);
  return {
    isArmed: (action: string) => current === action,
    /** Props for the button that asks before it runs `run`. */
    props: (action: string, run: () => void) => ({
      onClick: () => {
        if (current === action) {
          setArmed(null);
          run();
        } else {
          setArmed({ scope, action });
        }
      },
      onBlur: () => setArmed(null),
    }),
  };
}
