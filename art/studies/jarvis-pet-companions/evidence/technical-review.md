# Technical review (2026-10-02)

## Built

- `scripts/art/build_pet_companions.py` (Blender 5.0.1, headless) writes
  `source/pets.blend`, one `exports/<pet>.glb` per pet and
  `source/build-report.json`. The runtime copies live in
  `jarvis/ui/web/frontend/src/assets/society/companions/pets/`.
- Per pet: 2.5k-7.2k triangles, 55-166 KB, no textures; heights 0.25-0.53 m
  before the office scale in `petCompanions.ts`.

## Checked

- `petModels.test.ts` loads every shipped GLB with three's GLTFLoader: every
  pivot `petRig.ts` animates exists, the model stands on y = 0, its height
  matches `modelHeightM`, and its eyes face +Z.
- `petRig.test.ts`: gait phase follows ground covered (no sliding), trot is
  diagonal, wings mirror, reduced motion freezes every gait, sleep shuts eyes.
- `gigiFlight.test.ts`: ground mode stays on the floor without lean or bank;
  ground pets follow behind the feet rather than beside the shoulder.
- `evidence/offline-render-sheet.png`: Blender Cycles review renders, front
  three-quarter and side, of all six pets. Offline only.

## Not verified

- The pets inside the running office map (WebView or a visible Chrome tab):
  the Chrome extension was not available to the authoring session, and no
  headless browser is used on this machine. Gait look, scale against the
  1.3 m figures, and the voxel figure of a drawn pet remain to be seen live.
- Frame time with a pet companion was not measured.
