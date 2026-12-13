# Redistribution review, 12 December 2026

**Release status: unresolved.** There are confirmed omissions in notice coverage
and distribution questions that require evidence about the artifact and its
intended use. This engineering review cannot establish that a specific past
distribution was unlawful or that a new release is cleared.

## Coverage and evidence

The root project and board backend declare Apache-2.0. The SDK separately
declares MIT. The standalone SDK and board source directories lacked license
texts for their wheels. They now use the project's retained MIT text and the
Apache text respectively. The board Docker build copies the license too.
The example depends only on the local SDK and has no separate grant declared.

The [inventory](inventory.json) maps every reviewed package version to inputs,
archive, digest, declaration, document paths and document hashes. Its review
section lists the individual findings. Counts below describe this snapshot.

| Evidence | Coverage | Limit |
| --- | --- | --- |
| Python | 529 versions across the base, optional, development, build, isolated browser and voice inputs | One representative archive per version. SQLAlchemy and PyNaCl are samples for the unlocked board. Default torch and torchaudio builds sample the separate realtime installer. CUDA variants require their own review. |
| npm | 840 distinct versions across the web and shell locks, including development and platform packages | 358 locked identities appeared as headings in the clean production web notices. A lock entry alone does not establish shipment. |
| Repository | 516 tracked binary, artwork, model and media paths plus source ledgers, patches, templates and legal documents | Identity and provenance checks cannot establish authorship of unmarked copies. |
| Local interpreter | 247 installed distributions at initial inspection, 167 exact inventory matches, 12 without a detected document | Includes old versions and unrelated tools. A locally installed build does not define the release graph. |
| Earlier local Windows folder | 41 distribution metadata directories, 34 exact matches and 531 DLL, PYD or EXE files below the runtime root | Metadata is incomplete. The adjacent build manifest had no components and cannot substantiate the folder. No equivalence to a published installer was assumed. |

The old Windows web notice was 1,195 bytes and covered the material icon theme
alone. The folder lacked a top-level project license and NOTICE and a separate
interpreter notice. No stand-alone license was found for its tokenizers
0.22.2 distribution. Rebuild and recheck any affected distribution. Adding
notices here does not update old installers. The current build combines
Vite's emitted-module notices, graph-specific PyInstaller notices and a
broader supplemental inventory. The spec also looks for CPython's LICENSE.txt
in the build installation. Treat a missing interpreter notice as a release
finding. Review build images, OS libraries, installers and all transitive
native components for each target.

## Decisions before distribution

1. **Models.** The two ONNX backbones match the openWakeWord v0.5.1 release
   byte for byte. The [upstream license section](https://github.com/dscripka/openWakeWord#license)
   distinguishes code from pre-trained models. [Issue 338](https://github.com/dscripka/openWakeWord/issues/338)
   concerns these exact files. Obtain model-specific evidence before commercial
   distribution. If [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/)
   applies, respect noncommercial use and share-alike for adaptations. The
   attribution and candidate terms now travel with the distribution. No named
   wake classifier is shipped. Separately check runtime downloads and any
   installer cache, including per-language Vosk models, Piper voices, Parakeet
   and other model weights. The local catalog disables two NC options, ChatTTS
   and MMS. A disabled entry is not evidence that weights were bundled.
2. **Native audio and video.** The Windows PyAV 17.1.0 wheel and the older
   frozen folder have the same avcodec DLL, SHA-256
   `518e7467c753c24a0fa639eeb46291ccdc4d7d22acbc7e77ecbf83f1313b096d`.
   Both x264 and x265 DLLs and enable flags were present, without a matching
   enable-gpl string. The 15.1.0 Windows sample also had both codecs. Its
   Windows sample does not settle the macOS ARM pin. Obtain the exact
   [FFmpeg build and source history](https://ffmpeg.org/legal.html), codec
   grants or a compliant redistribution route. Inspect OpenCV, Chromium,
   Qt multimedia and hardware codecs independently.
   The Windows sherpa-onnx 1.13.4 extension matched the frozen file, SHA-256
   `f52edb4c489f9dcbc8d6e5a6fa0e9c38a00b7ea9fc216c5e39a424bc1a1545a1`.
   Versions 1.13.4 and 1.13.8 and their core C API DLLs contained
   `espeak_ng` and `espeak_Initialize` strings. Confirm linked code and
   [GPL obligations](https://github.com/k2-fsa/sherpa-onnx/issues/3731).
   Symbols are evidence for investigation, not proof of a license grant.
3. **GPL and mixed terms.** Review win10toast-click, MouseInfo and
   python3-xlib in the desktop graph before combining or freezing. The last
   declares GPLv2 while some headers allow later versions. PyMsgBox has a GPL
   classifier and a BSD text. proxy-tools declares MIT but its source and
   upstream license say BSD. Resolve inconsistencies with upstream. Under
   [Apache's compatibility guidance](https://apache.org/licenses/GPL-compatibility.html),
   GPLv3 may govern a combined derivative containing Apache code. Apache-2.0
   alone cannot cover the GPL portions and GPLv2-only has an incompatibility.
   Aggregation, separate installation and derivation require separate factual
   analysis. No top-level AGPL or SSPL declaration was found.
4. **Conditional and commercial terms.** Check [Qt module eligibility and
   replacement rights](https://www.qt.io/development/open-source-lgpl-obligations)
   for PySide6 and Shiboken. Review LGPL libraries including pynput, pystray,
   python-xlib, python-telegram-bot, num2words and soxr for corresponding
   source, changes and relinking. Keep MPL obligations file-specific for
   certifi, hypothesis, pathspec and tqdm. Review the EPL option for AsyncSSH,
   the BSD option for Paho, the Apache option for DOMPurify, and retain both
   notices for dateutil. Check PyInstaller's exception and hook terms.
   Embedded hits include GCC runtime exceptions in NumPy/SciPy, FreeType
   alternatives in Pillow, adodbapi in pywin32 and autocommand in setuptools.
   Verify NVIDIA SDK, cuBLAS, NVRTC, cuDNN and CUDA redistribution terms per
   binary. Never infer a commercial grant from installation. The local
   environment also contained the retired pvporcupine and an untracked
   sqlite-vec version. Exclude stale extras from clean release environments.
5. **Attribution and assets.** Confirm original copyright notices for dlv,
   guid-typescript, stackback, stats-gl, browser-use-sdk and fetch-use. The
   supplement preserves known credits and standard terms without inventing
   authorship or dates. pypiwin32 223 contains only metadata in the inspected
   wheel, with no identified license. Confirm its status before copying it.
   Verify any additional upstream NOTICE files even where the archive contains
   a standard Apache text. Preserve [Apache section 4](https://www.apache.org/licenses/LICENSE-2.0)
   attributions and modification statements.

## Source and media review

- The retained third-party tree covers the thread, computer and agent code,
  explorer sprite and rules, icon providers, whiteboard, streaming libraries
  and auxiliary bundled modules. See the source comments, root NOTICE,
  frontend notice sources and per-directory logo ledgers. The production web
  notices now credit the Computers revision, Codicons artwork and Lucide
  glyph explicitly. Keep OFL texts with the three font packages and preserve
  each whiteboard font's terms, including the MIT font. Check reserved names
  when modifying fonts. CC BY content needs attribution and change records.
- Review Cal.com, Higgsfield, Cartesia, Inworld and LiteLLM artwork where the
  ledger says vendor asset. Confirm copyright permission and trademark use
  separately. Keep the upstream Electron LICENSE and Chromium notices with
  the provisioned runtime. The shell's npm package is a downloader. The
  application does not include that runtime in its shell source directory.
- The builtin skill guide has an Apache text. The documentation templates
  identify the Diataxis source. The local speech patches target an Apache
  0.2.12 archive. The browser helper, Silero VAD and speech dictionary retain
  their distinct notices. Review new externally supplied skill and marketplace
  templates at import. The map geocoder references Natural Earth.
- Figure records identify CC0 KayKit contributions and local geometry. The
  factory history records Blender generation. Review media creation records
  before redistributing the demo, mascot derivatives, ringback and synthetic
  clips. The historical CC BY soundtrack credit describes an earlier film.
  The terrain ledger preserves the special Copernicus attribution and
  disclaimer and CC0 surface credits. Keep them on export. Engine tools and
  downloaded editor content require separate terms. No rights in a commercial
  engine follow from the project's license.

A release review should retain the exact archives, hashes, compiler flags,
changes, source and relinking materials or applicable grants, and distribution
locations. Resolve the relevant reviews with the product owner and legal
counsel before shipping. The strict check reports the whole repository's open
questions, including tools outside the proposed release.
