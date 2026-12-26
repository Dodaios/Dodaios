/** A new jump replaces any unfinished jump within the same conversation. */
const pending = new WeakMap<HTMLElement, AbortController>();

/**
 * When a long jump exposes previously skipped rows their measured heights can
 * move the destination. Correct the position once, after layout, unless the
 * reader took over. Other surfaces keep their native scroll behavior.
 */
export function revealChatMessage(target: Element, behavior: ScrollBehavior | "navigation" = "smooth"): void {
  if (typeof target.scrollIntoView !== "function") return;
  const column = target.closest(".dodaios-chat-column[data-select-all]");
  const viewport = column?.closest<HTMLElement>("[data-radix-scroll-area-viewport]");
  if (!viewport) {
    target.scrollIntoView({ behavior: behavior === "navigation" ? "smooth" : behavior, block: "center" });
    return;
  }
  pending.get(viewport)?.abort();
  const controller = new AbortController();
  pending.set(viewport, controller);
  const { signal } = controller;
  const root = viewport.closest(".dodaios-chat-root") ?? viewport;
  const cancel = () => {
    controller.abort();
    if (pending.get(viewport) === controller) pending.delete(viewport);
  };
  for (const event of ["pointerdown", "wheel", "touchstart", "keydown"]) {
    root.addEventListener(event, cancel, { signal, capture: true, passive: true });
  }
  const settle = () => requestAnimationFrame(() => {
    if (signal.aborted) return;
    cancel();
    if (!target.isConnected || !viewport.contains(target)) return;
    const box = viewport.getBoundingClientRect();
    if (!box.height) return;
    const row = target.getBoundingClientRect();
    if (Math.abs((row.top + row.bottom) - (box.top + box.bottom)) > 2) {
      target.scrollIntoView({ block: "center", behavior: "instant" });
    }
  });
  // A notification or memory can land while a newly opened conversation is
  // still pinning its tail. Land before that pin can interrupt a smooth glide.
  const glide = behavior === "smooth" && "onscrollend" in viewport &&
    !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  if (glide) viewport.addEventListener("scrollend", settle, { once: true, signal });
  target.scrollIntoView({ behavior: glide ? "smooth" : "instant", block: "center" });
  if (!glide) requestAnimationFrame(settle);
}
