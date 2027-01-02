# T1 — Add Nelson procedural design and generate assets

- Create `scripts/pets/designs/nelson.py` implementing `design(bp) -> PetDesign`.
- Register `"nelson"` in `DESIGN_MODULES` in `scripts/pets/build_pets.py`.
- Run `python scripts/pets/build_pets.py --only nelson` to emit `dodaios/ui/pets/builtin/nelson/{pet.json,sheet.png,acts.png}`.
- Visually inspect both generated PNGs to verify silhouettes, expressions, scarf/clasp readability, and animation frames.
