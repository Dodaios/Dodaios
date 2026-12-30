import { useEffect, useRef } from "react";
import "./threadCall.css";

/** How long a word stands before it fades, and when it gives its place up. */
const STAYS_MS = 1900;
const GONE_MS = 2450;

/** How long saying a word takes: no agent says which word it is at, so this is the pace of speech. */
export function wordMs(word: string): number {
  const spoken = 120 + 36 * Math.min(12, word.length);
  return spoken + (/[.!?…:]["')\]]?$/.test(word) ? 420 : /[,;–—]$/.test(word) ? 160 : 0);
}

/**
 * What the agent says, as one centred line above the message box. The words
 * come at the pace of speech and go again on their own. Hidden from screen
 * readers: the same words stand in the chat.
 */
export function SpokenCaption({ text, speaking }: { text: string; speaking: boolean }) {
  const track = useRef<HTMLDivElement | null>(null);
  const said = useRef({ text: "", words: 0 });

  useEffect(() => {
    const line = track.current;
    if (!line || !speaking || !text) return;
    // An answer that grows goes on where it was; another one starts anew.
    if (!text.startsWith(said.current.text)) said.current = { text, words: 0 };
    said.current.text = text;
    const words = text.split(/\s+/).filter(Boolean);
    let timer = 0;
    const glide = () => {
      const first = line.firstElementChild as HTMLElement | null;
      const last = line.lastElementChild as HTMLElement | null;
      if (first && last) line.style.transform = `translateX(${-(first.offsetLeft + last.offsetLeft + last.offsetWidth) / 2}px)`;
    };
    const say = () => {
      const word = words[said.current.words];
      if (!word) return;
      said.current.words += 1;
      const last = line.lastElementChild as HTMLElement | null;
      const span = document.createElement("span");
      span.textContent = `${word} `;
      span.style.left = `${last ? last.offsetLeft + last.offsetWidth : 0}px`;
      span.style.setProperty("--stays", `${STAYS_MS}ms`);
      line.append(span);
      // An empty line starts in the middle instead of gliding there.
      if (!last) line.style.transition = "none";
      glide();
      if (!last) { void line.offsetWidth; line.style.transition = ""; }
      window.setTimeout(() => { span.remove(); glide(); }, GONE_MS);
      timer = window.setTimeout(say, wordMs(word));
    };
    say();
    return () => window.clearTimeout(timer);
  }, [text, speaking]);

  return <div aria-hidden className="call-caption w-full text-[15px] leading-6 text-muted-foreground" data-testid="thread-call-caption"><div ref={track} /></div>;
}
