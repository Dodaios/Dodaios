import { useLayoutEffect, useRef, type RefObject } from "react";

/** The scrollable field that owns a dictation, plus the optional syntax backdrop. */
export interface DictationField {
  ref: RefObject<HTMLTextAreaElement | { readonly scrollElement: HTMLElement | null } | null>;
  value: string;
  mirror?: RefObject<HTMLElement | null>;
}

function element(ref: DictationField["ref"] | undefined): HTMLElement | null {
  const box = ref?.current;
  if (!box) return null;
  return "scrollElement" in box ? box.scrollElement : box;
}

/**
 * Programmatic writes can grow beyond max-height without moving the viewport.
 * Follow once per frame after sizing, without moving focus, selection or the
 * surrounding chat. Reviewing earlier words pauses following until the end.
 */
export function useDictationTail(field: DictationField | undefined, active: boolean, final: boolean) {
  const { ref, mirror, value } = field ?? {};
  const following = useRef(true);
  const previous = useRef(0);
  const frame = useRef<number | null>(null);

  useLayoutEffect(() => {
    const box = element(ref);
    if (!active || !box) return;
    following.current = true;
    previous.current = box.scrollTop;
    const track = () => {
      const top = box.scrollTop;
      if (top < previous.current || !following.current) {
        following.current = box.scrollHeight - box.clientHeight - top <= 2;
      }
      previous.current = top;
    };
    box.addEventListener("scroll", track, { passive: true });
    return () => box.removeEventListener("scroll", track);
  }, [active, ref]);

  useLayoutEffect(() => () => {
    if (frame.current !== null) cancelAnimationFrame(frame.current);
    frame.current = null;
  }, [active, ref]);

  useLayoutEffect(() => {
    if ((!active && !final) || !following.current || frame.current !== null) return;
    const box = element(ref);
    if (!box) return;
    frame.current = requestAnimationFrame(() => {
      frame.current = null;
      if (!following.current || box !== element(ref) || !box.isConnected) return;
      const bottom = Math.max(0, box.scrollHeight - box.clientHeight);
      // The reader can move the viewport before its scroll event arrives.
      // A shorter recognition correction may also clamp it to a new end.
      const top = box.scrollTop;
      if (top + 1 < previous.current && top + 2 < bottom) {
        following.current = false;
        return;
      }
      previous.current = bottom;
      box.scrollTop = bottom;
      if (mirror?.current) mirror.current.scrollTop = bottom;
    });
  }, [active, final, ref, mirror, value]);
}
