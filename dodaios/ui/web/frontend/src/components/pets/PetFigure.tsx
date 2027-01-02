import { PetMotion } from "@/components/pets/PetMotion";
import { PetSprite, integerScaleFor } from "@/components/pets/PetSprite";
import { ShaderPetCanvas } from "@/components/pets/ShaderPetCanvas";
import type { PetState } from "@/lib/petStates";
import type { Gesture } from "@/lib/presence";
import { isMotionPet, isShaderPet, type Pet } from "@/lib/petsApi";

/**
 * Any pet, in one state, in a `size` box: the one place that knows a pet can
 * be drawn from a sprite sheet (`PetSprite`) or from a poster and video clips
 * (`PetMotion`). Every surface that shows a pet — the assistant's marks, the
 * onboarding guide, an agent wearing a pet, the pets page — draws through
 * here, so a new format reaches all of them at once.
 *
 * `crisp` keeps a sprite at a whole-number scale that fits `size` (the pets
 * page and the guide); without it a sprite fills `size` exactly. Footage
 * always fills `size`.
 */
export function PetFigure({
  pet,
  state,
  gesture = null,
  gestureKey = 0,
  size,
  crisp = false,
  label,
  className,
}: {
  pet: Pet;
  state: PetState;
  /**
   * A motion pet plays this gesture's clip once when it has one; meanwhile
   * every pet shows `state` (the gesture's fallback row, chosen by the caller).
   */
  gesture?: Gesture | null;
  /** Changes when the same gesture starts again, so the clip replays. */
  gestureKey?: number;
  /** Edge length of the box in CSS pixels (the largest edge when `crisp`). */
  size: number;
  crisp?: boolean;
  label?: string;
  className?: string;
}) {
  if (isShaderPet(pet)) {
    return <ShaderPetCanvas pet={pet} state={state} size={size} label={label} className={className} />;
  }
  if (isMotionPet(pet)) {
    return <PetMotion pet={pet} state={state} gesture={gesture} gestureKey={gestureKey} px={size} label={label} className={className} />;
  }
  if (crisp) {
    return (
      <PetSprite
        pet={pet}
        state={state}
        scale={integerScaleFor(pet.frame_size, size)}
        label={label}
        className={className}
      />
    );
  }
  return <PetSprite pet={pet} state={state} px={size} label={label} className={className} />;
}
