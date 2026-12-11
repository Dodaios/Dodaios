import { useEffect, useState } from "react";
import { useReducedMotion } from "framer-motion";
import { Loader2, PawPrint } from "lucide-react";

import { PageHeader } from "@/components/layout/PageHeader";
import { PetSprite, integerScaleFor } from "@/components/pets/PetSprite";
import { Button } from "@/components/ui/button";
import { pickActivePet, usePets } from "@/hooks/usePets";
import { useT } from "@/i18n";
import { PET_STATES } from "@/lib/petStates";
import type { Pet } from "@/lib/petsApi";

/**
 * Settings → Dodaios Pet — showcases the single official Dodaios pet.
 *
 * Plays through all animation states of the official Dodaios sprite sheet.
 */

/** How long the big preview holds each state before showing the next. */
const STATE_CYCLE_MS = 2500;
/** Largest edge of the big preview sprite, in px. */
const HERO_SPRITE_PX = 168;

function useStateCycle(enabled: boolean): number {
  const [index, setIndex] = useState(0);
  useEffect(() => {
    if (!enabled) {
      setIndex(0);
      return;
    }
    const timer = window.setInterval(
      () => setIndex((current) => (current + 1) % PET_STATES.length),
      STATE_CYCLE_MS,
    );
    return () => window.clearInterval(timer);
  }, [enabled]);
  return index;
}

export function PetsView() {
  const t = useT();
  const pets = usePets();

  const data = pets.data;
  const activePet = pickActivePet(data);

  const describe = (pet: Pet) => {
    const key = `pets.builtin.${pet.id}.description`;
    const localized = pet.builtin ? t(key) : key;
    return localized !== key ? localized : pet.description;
  };

  return (
    <div
      data-testid="pets-view"
      className="flex h-full flex-col overflow-y-auto bg-background px-8 pb-10 scrollbar-jarvis"
    >
      <div className="w-full max-w-[1400px]">
        <PageHeader
          icon={<PawPrint />}
          title={t("pets.title")}
          description={t("pets.subtitle")}
        />

        {pets.isError ? (
          <div className="rounded-xl border border-border bg-card p-5" role="alert">
            <p className="text-base text-destructive">
              {t("pets.load_error").replace("{0}", (pets.error as Error).message)}
            </p>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="mt-3"
              onClick={() => void pets.refetch()}
            >
              {t("common.retry")}
            </Button>
          </div>
        ) : (
          <ActivePetCard
            pet={activePet}
            loading={!data}
            description={activePet ? describe(activePet) : ""}
          />
        )}
      </div>
    </div>
  );
}

function ActivePetCard({
  pet,
  loading,
  description,
}: {
  pet: Pet | null;
  loading: boolean;
  description: string;
}) {
  const t = useT();
  const reduced = useReducedMotion() ?? false;
  const stateIndex = useStateCycle(Boolean(pet) && !reduced);
  const state = PET_STATES[stateIndex];
  const stateLabel = t(`pets.states.${state}`);

  return (
    <section
      data-testid="pets-active-card"
      aria-label={t("pets.preview_title")}
      className="grid gap-5 rounded-xl border border-border bg-card p-5 lg:grid-cols-[minmax(0,300px)_minmax(0,1fr)]"
    >
      <div className="flex flex-col items-center justify-center gap-3 rounded-lg bg-secondary/60 px-4 py-5">
        <div className="grid h-[180px] w-full place-items-center">
          {loading ? (
            <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" aria-hidden />
          ) : pet ? (
            <PetSprite
              pet={pet}
              state={state}
              scale={integerScaleFor(pet.frame_size, HERO_SPRITE_PX)}
              label={`${pet.name}: ${stateLabel}`}
            />
          ) : null}
        </div>
        {pet && (
          <span
            data-testid="pets-state-label"
            className="rounded-full border border-border bg-background px-2.5 py-0.5 text-xs font-medium text-muted-foreground"
          >
            {stateLabel}
          </span>
        )}
      </div>

      <div className="flex min-w-0 flex-col">
        <p className="text-sm text-muted-foreground">{t("pets.preview_title")}</p>
        <p className="mt-0.5 truncate text-lg font-semibold text-foreground-strong">
          {loading ? "\u00a0" : pet ? pet.name : "Dodaios"}
        </p>
        <p className="mt-1 text-sm text-muted-foreground">{loading ? "" : description}</p>
      </div>
    </section>
  );
}
