# Dodaios wake model v2

> In this fork the detector is one engine among several. It runs only when the
> wake phrase is "Dodaios"; every other phrase uses the engines described in
> [CUSTOM-WAKE-WORD-DESIGN.md](CUSTOM-WAKE-WORD-DESIGN.md).

The application recognizes one word, **Dodaios**. The CPU detector accepts
little-endian signed 16-bit mono audio at 16 kHz. It keeps 15,520 samples
(970 ms), evaluates every 60 ms and requires two consecutive scores of at
least 0.99. Each candidate window also needs 150 ms of signal above the
activity floor (five of 32 DC-removed 30 ms frames) and at least 90 ms
(three active frames) showing both a true local autocorrelation peak at
voice pitches (67–400 Hz, lags 40..240 compared with their immediate
neighbors 39..241 so low-frequency rumble main-lobe tails at lag 40
cannot slip through) and speech-band spectral dominance (250–4000 Hz,
bins 16..256 of the 1024-point FFT, at least 40% of total frame power).
This check runs only on candidate scores. The heartbeat counts rejected
windows as `unvoiced_windows`. Adjacent windows overlap by 910 ms, so
this counter does not measure individual false activations.
The idle pipeline masks its own tracked playback and a 500 ms output
tail on the detector input. A dictation owns the microphone until it
finishes. Wake drops results from before a dictation took over and ignores
late callbacks overlapping its release. The detector suppresses repeat
triggers for two seconds. A missing or damaged asset leaves Call available.
No recognition step sends audio to a service or downloads models. Speech
after activation follows the configured conversation provider.

## Computer playback

With echo cancellation enabled (`audio.echo_cancellation = true`, passing
`compare_output=True` to `DodaiosWakeProvider`), playback guarding
adapts to each operating system's zero-permission capabilities:

- **Windows and Linux:** the desktop listener opens the default output
  loopback monitor (`dodaios/plugins/wake/playback_reference.py`) when
  available and keeps up to two seconds of stereo output in memory during
  wake listening. It never substitutes a microphone for the monitor,
  writes this buffer to disk or sends it to a service. Handing off the
  microphone ends the comparison. The detector compares voiced candidates
  with each output channel at different delays using waveform correlation
  plus full-band and first-differenced RMS envelope correlation to
  tolerate resampling. A match suppresses overlapping windows
  (`echo_windows`). On Windows the WASAPI default render peak meter also
  guards faint candidates and covers loud ones while the monitor is
  opening or unavailable (`playback_windows`).
- **macOS:** macOS provides no zero-prompt render loopback or render peak
  meter (`AudioHardwareCreateProcessTap` and ScreenCaptureKit trigger a
  System Audio Recording TCC prompt). Instead,
  `dodaios/plugins/wake/macos_output.py` lazily loads the SIP-protected
  canonical system frameworks directly via `ctypes.CDLL`
  (`/System/Library/Frameworks/CoreAudio.framework/CoreAudio` and optional
  `/System/Library/Frameworks/AudioToolbox.framework/AudioToolbox`, without
  `ctypes.util.find_library`) on the detector worker thread and queries
  read-only HAL metadata with zero privacy prompts: default output and input
  IDs (`dOut`, `dIn `), alive state (`livn`), output and input streams
  (`stm#` on `outp`/`inpt`), global-scope running state (`gone` /
  `kAudioDevicePropertyDeviceIsRunningSomewhere`) and process-local running
  state (`goin` / `kAudioDevicePropertyDeviceIsRunning`), output mute
  (`mute`), preferred stereo channels (`dch2`), output volume (`vmvc` via
  CoreAudio directly with AudioToolbox `AudioHardwareService*` and CoreAudio
  `volm` fallbacks), transport (`tran`), built-in data source (`ssrc`), jack
  sense (`jack`), and stream terminal type (`term`, capped at 64 streams).
  Output is treated as likely audible only when the device is alive, has
  output streams, is running, is not duplex with input (`dOut == dIn`, or
  the device has input streams on `inpt` and this process is running IO on
  it via `goin`, preventing self-lockout on duplex USB headsets, AirPods HFP,
  or speakerphones even when Dodaios's mic differs from macOS `dIn `), is
  not muted (element 0 or preferred stereo channels from `dch2`), has volume
  `None` (fixed-level HDMI/DisplayPort) or above `0.001`, is not virtual
  (`virt`), and is not headphones (raw `UInt32` headphone terminals
  `hdph`/`rspk`/USB `0x0302`/`0x0401`/`0x0402` with no speaker terminal
  `spkr`/`lfes`/`hdmi`/`dprt`/USB `0x0301`–`0x0405` so Multi-Output
  speaker+headphone groups remain guarded, built-in data source `hdpn` with
  explicit speaker source `ispk` taking precedence over `jack`, or Bluetooth
  `blue`/`blea` without a speaker terminal). With `compare_output=True`,
  `Detector.guard_unmonitored_output` applies the same playback hold
  (`playback_windows`, 970 ms) to loud candidates while speakers are likely
  audible; headphones, muted speakers, zero volume, duplex devices and idle
  speakers wake normally. Turning off `audio.echo_cancellation`
  (`compare_output=False`) keeps only the faint-copy guard so loud speech
  still wakes over active speakers.

**Platform limitations:** on Windows and Linux, the loopback monitor
cannot identify a separate physical device playing the word, output
routed elsewhere or playback outside the two-second buffer. On macOS,
because CoreAudio exposes no zero-prompt render peak meter or playback
PCM, `kAudioDevicePropertyDeviceIsRunningSomewhere` stays true whenever an
application keeps an open output IOProc on built-in speakers even while
emitting silence (for example a muted video call, an open DAW or a paused
browser tab during its ~5–15 s output release delay). During such silent
open-IOProc windows on built-in speakers, wake can be temporarily
suppressed until playback closes, headphones are used or echo
cancellation is disabled. On every OS, tracked app playback masking and
the model and voicing checks remain active.

## Moving on from the configurable detectors

Earlier versions let people pick a wake phrase and an engine (a speech-to-text match,
a grammar recognizer or their own model). That chain is retired. The app reads the
earlier activation switch unchanged and normalizes every earlier phrase and engine to
Dodaios. The next toggle removes the obsolete wake options in the same locked config
write. Existing files in the user's storage stay untouched, and no custom file is
opened, run or uploaded.

Only the read route and the activation, self-test and mic-level routes remain, so an old
client cannot install a model or change the phrase. The self-test verifies the packaged
checksum and the input level. Recognition is tested separately, with the
[offline wheel test](#held-out-evaluation).

## Model and data

The front end is unchanged from v1: a 25 ms Hann window, 15 ms frame step,
512-point real FFT and 32 triangular mel bands (80–7600 Hz) with relative
log-mel normalization. Model v2 uses three temporal `Conv1d` layers
(**56, 72 and 72** channels, kernel size 3, same padding), each with
`BatchNorm1d`, ReLU and max pooling by two (dropout 0.15 after block 2
and 0.25 after block 3), followed by `Flatten` and one linear layer
(`576 -> 1`) with sigmoid. At export, each `BatchNorm1d` layer is folded
algebraically into its preceding `Conv1d` weight and bias so runtime
inference stays an identical four-layer pure-NumPy pass (`w0..w3`,
`b0..b3`) with zero new dependencies. The export asserts NumPy scores
match PyTorch within `1e-5` on 128 real windows. The packaged
`dodaios.npz` is **137,114 bytes** (under the 200 KB asset cap) and ships
with a SHA-256 digest guarding against accidental damage.

Training uses two deterministic CPU stages (`torch.manual_seed(20261227)`,
`torch.use_deterministic_algorithms(True)`, AdamW with `weight_decay=1e-3`,
cosine learning-rate decay, batch size 128, light SpecAugment):

1. **Stage 1 (16 epochs, lr `2.5e-3` to `1.5e-4`):** 49,152 augmented
   970 ms windows sampled at 22% targets, 24% phonetically close words,
   20% stitched continuous multi-word speech, 18% overlapping 2- and
   3-talker babble, and 16% procedural non-speech noise (white/pink/brown
   noise, low-frequency rumble and mains hum, keyboard clicks, desk
   thuds, throat-clear/cough-like bursts, and tonal chimes/music).
   Augmentations apply 256 precomputed synthetic diffuse room impulse
   responses (`RT60` 0.10–0.75 s), laptop-speaker and distant-microphone
   EQ filters, speed/pitch warping (0.84–1.16x), active-speech SNR mixing
   (3–48 dB), gain scaling, and PCM16 quantization.
2. **Stage 2 hard-negative mining (8 epochs, lr `6e-4` to `6e-5`):**
   scores a fresh 49,152-window training-only negative pool, keeps the
   4,096 highest-scoring confusions alongside 4,096 fresh positives and
   the Stage 1 windows, and fine-tunes from Stage 1 weights.

No pretrained features, weights, transcripts, microphone recordings or
third-party speech corpora are inputs.

| Split | Synthetic voice variants | Source clips | Purpose |
| --- | --- | ---: | --- |
| Train | m1, m2, m4, m5, m7, f1, f2, f4 | 8,768 | 3 target spellings (12 repeats) + 121 `CLOSE` + 117 `OTHER` prompts across 4 languages; Stage 1 + Stage 2 augmented windows with room reverb, speaker/mic EQ, babble and procedural noise |
| Development | m3, f3 | 2,096 | Export verification, noise/reverb robustness and decision-rule checks |
| Test | m6, f5, croak, whisper | 864 | Held out until detector, weights and confirmation rule were fixed (20 `TEST_CLOSE` + 10 `TEST_OTHER`; unchanged test prompts, voices and synthesis logic from v1, giving identical bytes on the same OS/SciPy host) |

Voice suffixes (`TRAIN`, `DEV`, `TEST`) and all newly added v2 prompts in
`CLOSE` and `OTHER` are strictly disjoint from the held-out test split
(`TEST_CLOSE`, `TEST_OTHER`). As in v1, four original v1 negative words
(`Radios`, `dodos`/`Dodos`, `daios`/`Daios`, and `adios`/`Adiós`) appear
in both `CLOSE` and `TEST_CLOSE`, with no shared speaker or waveform
across splits. Each split uses German, US English, Spanish and Italian
pronunciation rules in the same formant synthesizer. There are three
target spellings for pronunciation variation. The CI fixture
`tests/fixtures/dodaios-wake.npz` is unchanged from v1 (first target,
close word and unrelated phrase for development voice `de+f3`, padded by
4,000 and 6,400 zero samples and scaled by 12,000 before PCM16
conversion).

## Reproduction

The v2 reference run used Linux x86_64, CPython 3.12.16, CPU, one OpenBLAS
thread (`OPENBLAS_NUM_THREADS=1`) and three PyTorch threads
(`OMP_NUM_THREADS=3`). Run from the repository root in an isolated
environment. Dependency installation is the only step needing internet
access. Run each synthesis command as a fresh process. To reproduce the
reference bytes, use the same OS, numerical libraries and CPU
implementation.

```sh
python -m pip install numpy==2.1.3 scipy==1.18.1 espeakng-loader==0.2.4
python -m pip install torch==2.6.0 --index-url https://download.pytorch.org/whl/cpu
mkdir wake-run
python scripts/wake/corpus.py train wake-run/train.npz
python scripts/wake/corpus.py dev wake-run/dev.npz
python scripts/wake/corpus.py test wake-run/test.npz
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=3 python -m scripts.wake.train wake-run/train.npz wake-run/dodaios.npz
```

The Python scripts set the synthesis, clip selection and training seeds.
The reference SHA-256 digests are:

```text
2dc4ba68eb85f94ce18f995c721d630e926ac1265ad505de57ec0e75dab9c03d  train.npz
a90288cb53b829710b1ec853536bb7e9cf1bbf07cab5c2dc4c73ab609aa16c02  dev.npz
b39ea3c9518b3f6ff966a155a61cf3255cc9daa96d9de6a3855dbd382f872cae  test.npz
b93727fdd5dfcb4d3dd8a8205197a71fa475ab42669e5aad4082f1d54653dc76  dodaios.npz
```

Compare the generated weights with `dodaios/assets/wakeword/dodaios.npz`.
For a new model version, update `dodaios.npz`, `dodaios.sha256`,
`dodaios/assets/wakeword/NOTICE.txt`,
`tests/unit/assets/test_bundled_wakeword.py`, and
`external-licenses/{config.json,inventory.json,THIRD_PARTY_NOTICES.txt}`
together (verified with `python scripts/external_licenses.py --check`).
Evaluation loads the packaged weights. Use the project's release wheel
(or build the frontend and run `python -m build --wheel`), install just
NumPy 2.1.3 and that wheel with `--no-deps` in an empty environment, and
run the isolated offline checks below from the repository root. The smoke
test denies socket connections, DNS and datagram sends through an audit
hook, verifies the installed `jarvis.wakeword` entry point and replays
the CI fixture; `scripts/wake/evaluate.py` runs purely on stdlib + NumPy.

```sh
python -I scripts/wake/offline_smoke.py tests/fixtures/dodaios-wake.npz
python -I scripts/wake/evaluate.py wake-run/test.npz --minutes 60
```

## Held-out evaluation

### Official test split (`scripts/wake/evaluate.py test.npz --minutes 60`)

Each condition contains 384 target utterances, 320 similar-word negatives
and 160 unrelated negatives at the shipped 0.99 two-hit cutoff.

| Test voice | Clean detections | 10 dB noise | Room reverb (`RT60=0.40 s`) |
| --- | ---: | ---: | ---: |
| m6 | 96/96 | 90/96 | 96/96 |
| f5 | 96/96 | 91/96 | 95/96 |
| croak | 96/96 | 95/96 | 96/96 |
| whisper | 13/96 | 5/96 | 6/96 |
| All (v2) | 301/384 (78.4%) | 281/384 (73.2%) | 293/384 (76.3%) |

| Negative set | Clean | 10 dB noise | Room reverb (`RT60=0.40 s`) |
| --- | ---: | ---: | ---: |
| Similar words | 2/320 (0.62%) | 1/320 (0.31%) | 3/320 (0.94%) |
| Unrelated speech | 1/160 (whisper only; 0/120 voiced) | 0/160 | 0/160 |

Zero false activations occurred in 60 minutes of continuous generated
background noise, and 3 occurred in 3 minutes of reverberant 2-talker
babble stitched from held-out `TEST_CLOSE` and `TEST_OTHER` clips.

### v1 vs v2 false-trigger and recall benchmark

Replaying ~1.8 hours across 23 negative streams (non-speech noises plus
disjoint conversational speech and multi-talker babble under room reverb
and laptop-speaker EQ) and voiced held-out targets (`m6`, `f5`, `croak`,
n=288) through the shipped 2-hit `0.99` detector:

| Benchmark suite | v1 | v2 | Change |
| --- | ---: | ---: | ---: |
| Total FPs across all 23 negative streams (~1.8 hr) | 89 | 1 | -98.9% |
| All 9 non-speech noise/transient streams | 0 (0.0/hr) | 0 (0.0/hr) | 0 |
| Conversational speech + reverb (`RT60=0.40 s`, 10.7 min) | 12 (67.5/hr) | 0 (0.0/hr) | -100% |
| Conversational speech + reverb (`RT60=0.60 s`, 10.7 min) | 20 (112.6/hr) | 1 (5.6/hr) | -95.0% |
| Conversational speech + speaker EQ + reverb + 15 dB pink | 8 (45.0/hr) | 0 (0.0/hr) | -100% |
| 2- and 3-talker babble (clean & reverberant + 15 dB pink) | 33 (60–280/hr) | 0 (0.0/hr) | -100% |
| Voiced test targets: clean / quiet (`gain=0.008`) | 100% / 100% | 100% / 100% | 0 |
| Voiced test targets: room reverb (`RT60=0.35 s`) / far-field | 94.1% / 87.5% | 98.6% / 99.0% | +4.5 / +11.5 pts |
| Voiced test targets: embedded in speech + reverb + 15 dB pink | 93.1% | 99.3% | +6.2 pts |
| Voiced test targets: 5 dB pink noise | 74.3% | 77.4% | +3.1 pts |

In addition, the upgraded `_has_voicing` prefilter reduced raw voicing
pass rates (without the CNN) on `<100 Hz` rumble (`99.4% -> 0.0%`),
brown noise (`99.4% -> 0.0%`), and `<250 Hz` hum/rumble (`98.5% -> 0.0%`)
with zero target recall loss.

### Confirmation-rule check

Sweeping confirmation rules on Model v2 (`2-hit` current `min(s[t], s[t-1]) >= 0.99`,
`3-hit`, `spaced-2` with 120 ms gap, and `4-hit`) showed every rule
yielded the same single stream false positive (`1`), while `3-hit` added
60 ms of wake latency and lowered 5 dB target recall from `77.4%` to
`71.5%` (`4-hit`: `63.9%`). Two consecutive windows at `0.99` therefore
remains the shipped operating point.

## Limitations and required real-hardware audio tests

All quantitative accuracy numbers above come from synthetic voices
generated by one formant synthesizer and procedurally simulated room
reverb, speaker EQ and noise. Variants from one synthesizer are
correlated and do not represent individual human speakers; synthetic
whispered speech remains low-recall (13/96 clean). Automated tests on
Linux and Windows exercise the macOS CoreAudio probe via fakes, and
macOS CI runners execute only the read-only live CoreAudio smoke test
without physical speakers or microphones.

Before claiming physical-Mac acoustic acceptance, test on real macOS
hardware (Intel and Apple Silicon) across:

- Real human voices, accents and speaking distances (near-field laptop
  and across-room) in quiet and reverberant rooms, plus background
  conversation and TV/music playback.
- Physical MacBook speaker playback (YouTube, podcasts, calls, music) at
  low to high volume with `audio.echo_cancellation = true`, verifying
  speaker audio does not false-trigger while headphones, muted speakers,
  zero volume and `audio.echo_cancellation = false` still wake cleanly.
- Real CoreAudio routing transitions: plugging/unplugging 3.5 mm
  headphones, switching between built-in speakers and headphones,
  AirPods/Bluetooth headsets (A2DP and duplex HFP), Bluetooth speakers,
  duplex USB audio interfaces (`dOut == dIn`), fixed-level HDMI/DisplayPort
  outputs, and virtual audio drivers.
- Open-IOProc silence behavior on built-in speakers (muted video call,
  open DAW, paused browser tab release delay) to confirm recovery once
  playback stops or headphones are selected.

Testing with human voice corpora would require separately consented data.

## Provenance and redistribution

- The prompt lists, procedural noise, room-impulse and augmentation logic,
  architecture, training code, CI clips and trained parameters originate
  in this repository. They are distributed with Dodaios under the
  repository's [Apache License 2.0](../../LICENSE), to the extent rights
  apply. Commercial use and distribution are permitted. Retain the
  license and applicable notices and mark modified files. No trademark
  grant is implied.
- [eSpeak NG 1.52.0](https://github.com/espeak-ng/espeak-ng/tree/1.52.0)
  uses its bundled algorithmic formant voices. No MBROLA voice, cloned
  speaker or additional voice model is used. It runs only in the separate
  corpus process via [espeakng-loader](https://github.com/thewh1teagle/espeakng-loader)
  0.2.4 (MIT wrapper). The synthesizer is GPL-3.0-or-later. Commercial
  execution is allowed. Redistribution of the synthesizer itself requires
  compliance with the GPL, including corresponding source obligations.
  Neither the library nor its voice or dictionary files ship in the app.
  The rights assessment for generated speech relies on
  [GPLv3 section 2](https://www.gnu.org/licenses/gpl-3.0.html#section2)
  and the [original synthesizer author's output clarification](https://sourceforge.net/p/espeak/discussion/538920/thread/c6944a60/).
  The audio is synthesized from project prompts. It contains no copy of
  the program or a separately licensed recorded voice. This is the basis
  for using and distributing the generated audio and learned weights,
  including commercially. It is not a separate license grant from the
  fork's contributors.
- [Python](https://docs.python.org/3/license.html) (PSF-2.0) and
  [NumPy](https://github.com/numpy/numpy/blob/v2.1.3/LICENSE.txt)
  (BSD-3-Clause) are existing runtime dependencies.
  [SciPy](https://github.com/scipy/scipy/blob/main/LICENSE.txt)
  (BSD-3-Clause) resamples and filters training audio and
  [PyTorch](https://github.com/pytorch/pytorch/blob/v2.6.0/LICENSE)
  (BSD-style) trains the network. These two tools are unnecessary for
  detection. The licenses allow commercial use and redistribution with
  their respective copyright, permission and disclaimer notices. Retain
  bundled library notices when redistributing binaries and respect the
  BSD non-endorsement conditions. The model contains none of those binaries.
