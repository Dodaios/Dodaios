# Licensing

## Apache License 2.0 starting with 5.8.0

Dodaios is distributed under the [Apache License, Version 2.0](../LICENSE)
starting with version 5.8.0. See [NOTICE](../NOTICE) for attribution.
Third-party code, fonts, models, images, and native libraries retain their
own licenses and notices. The [trademark policy](legal/TRADEMARK.md) covers
the project name and logo.

## Release history

| Releases | License |
|----------|---------|
| up to and including 1.6.0 | MIT License |
| 2.0.0 up to and including 5.6.0 | Apache License 2.0 |
| 5.7.0 | MIT License |
| 5.8.0 onward | Apache License 2.0 |

Copies of earlier releases retain the terms they were published under. The
original texts are in the release tags: `git show v1.6.0:LICENSE`,
`git show v5.6.0:LICENSE`, and `git show v5.7.0:LICENSE`. The
[v5.7.0 MIT notice](legal/LICENSE-MIT-5.7.0.txt) accompanies material
previously distributed under MIT. Archived posts and release announcements
describe the releases available when they were published.

## Redistribution and contributions

- For releases under Apache 2.0, follow section 4: include the license, retain
  applicable notices, carry the attribution from `NOTICE`, and mark modified
  files. Preserve any other applicable notices, including the MIT copyright and
  permission notices for material from v5.7.0.
- Submit new contributions under Apache 2.0. Identify separately licensed
  material when submitting it and include the applicable notices. Existing
  contributions retain the terms under which they were granted.

## Third-party components

The warranty and liability disclaimers in an open-source license do not replace
its redistribution conditions. The project license also does not grant rights
in another party's trademarks. The project name and the assistant name chosen
by a user are separate labels; choosing an assistant name does not change any
bundled component's license.

### What builds from the corrected source include

The following describes the packaging corrections accompanying the linked
artifact audit. Previously published installers retain their original contents
until a separately verified release is published.

- The Python wheel carries the project and vendored component licenses in its
  distribution metadata. The desktop bundle also includes the `third_party/`
  license texts referenced by `NOTICE`.
- Each frontend build emits `THIRD_PARTY_NOTICES.txt` alongside its assets. It
  contains complete license texts for bundled packages and fonts, plus notices
  for copied source and artwork. These notices travel with the frontend in
  wheels and desktop bundles.
- The current onboarding terms are included in both wheel and desktop layouts.
  They describe the optional project-operated OAuth token broker as well as
  directly connected third-party services.

License files document permissions and conditions; they do not by themselves
prove that a particular native binary satisfies every condition. A source
checkout, a dependency installed by the user, and a frozen installer are
different distribution artifacts and must be assessed separately.

### Native libraries and models

Inspect the exact binaries in each release, including their transitive native
dependencies. In particular:

- `sherpa-onnx` has an Apache-2.0 top-level license, but some native builds
  include GPL-licensed eSpeak through `piper-phonemize`. Selecting sherpa rather
  than `piper1-gpl` does not establish that a distribution is free of GPL
  obligations. See the [upstream dependency discussion](https://github.com/k2-fsa/sherpa-onnx/issues/3731).
- PyAV's source license does not cover all bundled FFmpeg and codec binaries.
  Review the exact wheel's FFmpeg build options, external codecs, and any
  documented license exceptions. Preserve the notices and corresponding source
  or other materials required by the selected license route. See
  [FFmpeg's licensing guidance](https://ffmpeg.org/legal.html) and the
  [PyAV wheel discussion](https://github.com/PyAV-Org/PyAV/issues/2270).
- Downloaded voice and wake models have licenses separate from the engine that
  loads them. Record the model source, version, and applicable terms.

Keep an artifact-level inventory of component versions, file hashes, licenses,
upstream source/build references, and unresolved permissions. Claims of
commercial exceptions require the applicable grant, not only a package label
or a link to a vendor's sales page. Public source for this project alone is
not a substitute for the corresponding source of bundled third-party binaries.

The [v2.9.0 artifact inspection](https://github.com/Dodaios/Dodaios/blob/d67b631e6c17cdfe1fd86c1ccc3e44572791c51f/docs/legal/distribution-audit-2026-10-08.md)
records verified Windows and Linux package identities, observed components,
missing notices, and the limits of that inspection.

### Adapted source

The bundled Silero VAD model (`dodaios/assets/vad/`) retains its authors'
MIT license.

The Agentic IDE thread work log contains portions adapted from
[T3 Code](https://github.com/pingdotgg/t3code) @ `e22c880`, MIT License,
Copyright (c) 2026 T3 Tools Inc. The full text ships in
[`third_party/t3code/LICENSE`](../third_party/t3code/LICENSE), and every adapted
file names its source in a header comment.

The Computers settings page (`dodaios/ui/web/frontend/src/views/computers/surface.tsx`
and `ComputerRow.tsx`) contains portions of the settings layout, environment row,
status dot and empty state adapted from T3 Code @ `12069ee` under the same MIT
license; both files name their source in a header comment. The connection features of the same page — several addresses per computer, the SSH-config and Tailscale suggestions, the on/off switch, automatic placement and GitHub sharing (`dodaios/computers/ssh_config.py`, `tailscale.py`, `placement.py`, `github_access.py`; `views/computers/RouteList.tsx`, `Placement.tsx`, `GithubAccess.tsx`, `machineKind.tsx`) — adapt further portions of T3 Code @ `12069ee`, each credited the same way.

The Agentic IDE explorer's coloured file-type icons
(`dodaios/ui/web/frontend/src/components/agentic/sidePanel/explorer/fileIconSprite.ts`
and `fileIcon.ts`) contain SVG symbols and file-name rules copied from
[@pierre/trees](https://www.npmjs.com/package/@pierre/trees) 1.0.0-beta.6,
Apache License 2.0, Copyright 2025 Pierre Computer Company, full text in
[`third_party/pierre-trees/LICENSE`](../third_party/pierre-trees/LICENSE), plus a
colour table adapted from T3 Code @ `31f9d83` under the MIT license above.

The files and folders a thread's answer names are drawn as file references
(`dodaios/ui/web/frontend/src/components/agentchat/FileRefChip.tsx` and
`fileRefs.ts`), and a path that is not in the thread's folder as written is
looked up in the project (`components/agentic/threads/projectPathMatch.ts`).
The reference's look, its label rules and the lookup rules are adapted from
T3 Code @ `2c4310eb` under the MIT license above; each file names its source
in a header comment.

A few well-separated portions of NousResearch/hermes-agent (MIT, Copyright (c)
2025 Nous Research) are adapted into the agent code. Each adapted block names
its upstream file and commit in a header comment; the license text and the list
of adapted files live in [`third_party/hermes-agent/`](../third_party/hermes-agent/).

## Maintaining the external license inventory

Read the [distribution audit](../external-licenses/AUDIT.md) and
[review policy and manual sources](../external-licenses/config.json).
The [inventory](../external-licenses/inventory.json) is machine-readable.
Its document hashes point into the consolidated
[notices](../external-licenses/THIRD_PARTY_NOTICES.txt). Both generated
files ship in the wheel license directory and the desktop layout.

From the repository root with Python 3.11 or newer and Git, use these commands.

```sh
python scripts/external_licenses.py --check
python scripts/external_licenses.py --sync
python scripts/external_licenses.py --check --strict
python scripts/external_licenses.py --installed
python scripts/ci/run_gates.py --only external-licenses
```

- The regular gate is offline. It recomputes the tracked input hashes,
  package identities and scopes, validates integrity constraints and notice
  references, and rejects drift and unrecorded findings. It reads tracked
  paths from Git and their contents from disk. Stage new assets and source
  documents before syncing. The strict check also fails for outstanding
  reviews. A regular pass says the record is current, not that redistribution
  is approved.
- Sync downloads registry metadata and a representative archive per version
  without executing package code. Allow several GB of temporary space.
  Pass `--cache <private-directory>` outside the checkout for repeat runs.
  Omit the cache to refresh registry metadata. npm uses locked SRI. Python
  intersects available lock hashes, preferring universal or Windows x64
  wheels and recording the exact selected archive. For a pin without hashes
  the first digest comes from PyPI. Review it against the release source.
  Registry changes and new platform artifacts can change the selection.
- Review every diff. Add omitted notices under `external-licenses/sources/`
  with version-scoped supplements and upstream URLs. Keep the existing web
  source manifest for Vite exceptions. Only identify an unlabelled package
  from its actual text. Record unresolved conditions in the risks and review
  sections with the exact identity and declaration. The sync writes candidate
  files before returning failure for new findings. Do not copy the finding
  list into the policy without investigating it. Update manual credits,
  model hashes, source ledgers and modified-file headers as applicable.
  Rerun sync and check, then commit both generated files with the inputs.
- `--installed` emits JSON lines for the active interpreter. Pass a
  site-packages directory or extracted runtime root as its argument to
  inspect another layout. Compare against the actual frozen graph and
  verify native binaries independently. Metadata can be incomplete. Run
  the frontend build and inspect the shipped web notices after changes
  to frontend packages, fonts, copied code or artwork.

## External distribution metadata

Package-manager listings and release descriptions should identify the license
of the artifact they actually distribute. A listing pinned to an older MIT
release retains that description until its artifact is updated. External
listings and repository social-preview settings are not updated by changing
this file; verify them separately when publishing a release.
