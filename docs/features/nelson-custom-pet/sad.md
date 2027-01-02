# SAD — nelson-custom-pet

Size: **S** · Route: **quick** · Backlog: **BL-006**

## Design

Reuse the existing procedural pet pipeline without adding any runtime code, schema, or API changes:

1. `scripts/pets/designs/nelson.py`: self-contained `design(bp) -> PetDesign` module using the builder's shared shape/shading/FX helpers (`ellipse`, `polygon`, `rounded_rect`, `shade`, `fx_arcs`, `fx_sparkles`, `Frame`, `Pose`, `IdleAct`, `Anchors`).
2. `scripts/pets/build_pets.py`: append `"nelson"` to `DESIGN_MODULES`.
3. Generated assets under `dodaios/ui/pets/builtin/nelson/`: `pet.json`, `sheet.png` (8 x 10 cells at 48 px = 384 x 480 px), and `acts.png` (8 x 6 cells at 48 px = 384 x 288 px).
4. Companion parity: append `"nelson"` to `DEFAULT_PETS` in `dodaios/society/companion.py` and `dodaios/ui/web/frontend/src/components/society/companion/appearance.ts`.
5. Tests: append `"nelson"` to `EXPECTED_PETS` in `tests/unit/ui/pets/test_builtin_pets.py`.

## Visual Identity

- **Palette:** midnight-indigo cloak (`#131826`, highlight `#24304a`, ice-white rim `#eef4ff`), bright cyan scarf/collar (`#38d9f5` / `#8ef3ff`), warm gold star clasp (`#ffd23f`), round white eyes with cyan glint, cyan-emblem laptop and rising cyan/mint/gold sparkles in `working`.
- **Distinctness:** clearly differentiated from `dodaios` (pure ink black + white rim) by the midnight-indigo tone, cyan scarf/collar, gold star clasp, and steaming-mug `work_sip` act.
- **No magenta:** all pixels avoid `#FF00FF` (`COLOR_KEY`), with binary alpha via the existing PNG builder.
