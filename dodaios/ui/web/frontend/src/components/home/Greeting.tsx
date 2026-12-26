import { lazy, Suspense } from "react";

import { useUserName } from "@/hooks/useUserName";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { PetMark } from "@/components/pets/PetMark";

// The chips under the greeting fetch and read the roster; they are not
// needed for the first paint, so they arrive in their own chunk.
const GreetingSuggestions = lazy(() => import("@/components/home/GreetingSuggestions"));

/**
 * "Good morning, Ruben" — the front page's opening line, on both stages.
 *
 * The name comes from the Profile (useUserName); without one the greeting
 * simply has no name, it never invents one. The time of day follows the
 * machine's clock. `muted` shrinks it once a conversation is on screen so
 * the words being said, not the greeting, carry the page.
 *
 * `suggestions` adds two or three tappable chips under the line, drawn from
 * what falls due soon and the agents at work (GreetingSuggestions); on a
 * quiet day there are none and the greeting stands alone.
 */
export function Greeting({
  subtitle,
  muted = false,
  suggestions = false,
}: {
  subtitle?: string;
  muted?: boolean;
  suggestions?: boolean;
}) {
  const t = useT();
  const name = useUserName();
  const text = fill(t(greetingKey(new Date().getHours())), {
    name_part: name ? `, ${name}` : "",
  });

  return (
    <div
      className={cn(
        "flex w-full flex-col items-center text-center transition-[opacity,transform] duration-base ease-out-soft",
        muted && "scale-[0.88] opacity-70",
      )}
      data-testid="home-greeting"
    >
      <div className="flex items-center justify-center gap-3.5">
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-accent/15 text-accent ring-1 ring-accent/25">
          <PetMark size={30} reactive />
        </span>
        <h1 className="font-display-serif text-[32px] font-normal leading-tight tracking-tight text-foreground-strong [text-wrap:balance] sm:text-[38px]">
          {text}
        </h1>
      </div>
      {subtitle && !muted && (
        <p className="mt-2 max-w-md text-base text-muted-foreground">{subtitle}</p>
      )}
      {suggestions && !muted && (
        <Suspense fallback={null}>
          <GreetingSuggestions />
        </Suspense>
      )}
    </div>
  );
}

/** Morning until 12, afternoon until 18, evening after. */
export function greetingKey(hour: number): string {
  if (hour < 12) return "home.greeting_morning";
  if (hour < 18) return "home.greeting_afternoon";
  return "home.greeting_evening";
}
