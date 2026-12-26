# Dodaios wake model v1

The application recognizes one word, **Dodaios**. The CPU detector accepts
little-endian signed 16-bit mono audio at 16 kHz. It keeps 15,520 samples
(970 ms), evaluates every 60 ms and requires two consecutive scores of at
least 0.99. Each candidate window also needs 150 ms of signal above
the activity floor and 90 ms with evidence of periodic voicing. This
check runs only on candidate scores. The heartbeat counts rejected
windows as `unvoiced_windows`. Adjacent windows overlap by 910 ms, so
this counter does not measure individual false activations.
The idle pipeline masks its own tracked playback and a 500 ms output
tail on the detector input. A dictation owns the microphone until it
finishes. Wake drops results from before a dictation took over and ignores
late callbacks overlapping its release. The detector suppresses repeat
triggers for two seconds. A missing or damaged asset leaves Call available.
No recognition step sends audio to a
service or downloads models. Speech after activation follows the configured
conversation provider.

## Computer playback

With echo cancellation enabled, the Windows and Linux desktop listener
uses the default output monitor when available. It keeps up to two seconds
of stereo output in memory during wake listening. It never substitutes a
microphone for the monitor, writes this buffer to disk or sends it to a
service. Handing off the microphone ends the comparison.

The detector compares voiced candidates with each output channel at
different delays. It checks waveform correlation and compares the RMS
contours of both the original and first-differenced signals to tolerate
resampling. A match suppresses overlapping windows. On Windows the output
peak meter also guards faint candidates and covers loud ones while the
monitor is opening or unavailable. This fallback can suppress a real
request during unrelated playback. The heartbeat counts rejected windows
in `echo_windows` and `playback_windows`.

The monitor cannot identify a separate device playing the word, output
routed elsewhere or playback outside the retained interval. Without an
output monitor or meter, including on macOS, the detector still masks
tracked app playback and applies the same model and voicing checks.

## Model and data

The front end uses a 25 ms Hann window, 15 ms frame step, 512-point real
FFT and 32 triangular mel bands. The network has three temporal convolution
layers (48, 64 and 64 channels), each with ReLU and max pooling, then one
linear output and sigmoid. The export verifies the NumPy scores against
the trained network on 128 windows. The package stores only numeric arrays
and a SHA-256 digest. The digest guards against accidental damage.
Training uses AdamW with binary cross-entropy, batch size 128 and 18 epochs
from random initialization. No pretrained features, weights, transcripts,
microphone recordings or third-party speech corpora are inputs.

| Split | Synthetic voice variants | Source clips | Purpose |
| --- | --- | ---: | --- |
| Train | m1, m2, m4, m5, m7, f1, f2, f4 | 2,848 | 32,768 seeded windows with speech, pitch and speed variation, reflections, changes in gain and microphone response, noise and interfering speech |
| Development | m3, f3 | 712 | Export debugging and noise robustness checks |
| Test | m6, f5, croak, whisper | 864 | Held out until the detector, weights and decision rule were fixed |

The voice suffixes are disjoint across splits. Each uses German, US English,
Spanish and Italian pronunciation rules in the same formant synthesizer.
There are three spellings of the target for pronunciation variation. Test
negatives include near words such as “Dorian”, “Adiós” and “Daios”, and
unrelated phrases. Some negative words occur in more than one split.
There is no shared waveform across speakers. The CI fixture
`tests/fixtures/dodaios-wake.npz` uses only the first target, close word
and unrelated phrase for development voice de+f3, padded by 4,000 and
6,400 zero samples and scaled by 12,000 before conversion to PCM16.

## Reproduction

The reference run used Windows x64, CPython 3.12.12, CPU, one OpenBLAS
thread, three PyTorch threads. Run from the repository root in an isolated
environment. The dependency installation is the only step needing internet
access. The generated files in this example go into a new scratch directory.
Run each synthesis command as a fresh process. To reproduce the reference
bytes, use the same OS, numerical libraries and CPU implementation.

```sh
python -m pip install numpy==2.1.3 scipy==1.18.0 torch==2.6.0 espeakng-loader==0.2.4
mkdir wake-run
python scripts/wake/corpus.py train wake-run/train.npz
python scripts/wake/corpus.py dev wake-run/dev.npz
python scripts/wake/corpus.py test wake-run/test.npz
python -m scripts.wake.train wake-run/train.npz wake-run/dodaios.npz
```

The Python scripts set the synthesis, clip selection and training seeds.
Set `OPENBLAS_NUM_THREADS=1` and `OMP_NUM_THREADS=3` before training.
Two independent synthesis and training runs on the reference host gave
the same input and weight hashes. The hashes below are SHA-256.

```text
662bce6aab3f099893ed9f51e84ea19e5843e18661e56a1f88416e2ab7a35cff  train.npz
1b25a46a1a08111282c80e0ce3f2f99cd73854006a72e83f0c9291df69f319c3  dev.npz
7ccd6be77f92c397ce1a08210f4aa727d7fe9f1aa2b596c69d27e9c7ae23c77a  test.npz
b7172ba895eb52278971b1c1f5ead493c6a0b734dff02af9f9eab6347997031e  dodaios.npz
```

Compare the generated weights with `dodaios/assets/wakeword/dodaios.npz`.
For a new version, replace both the weights and digest together and rerun
the tests. Evaluation loads the packaged weights. Use the project's release
wheel (or build the frontend and run `python -m build --wheel`). In another
empty environment install just NumPy 2.1.3 and that wheel with `--no-deps`.
Run the following with its interpreter from the repository root. The
isolated flag excludes the checkout and user packages. The smoke test
also denies socket connections, DNS and datagram sends through an audit
hook, checks the installed entry point and replays the CI fixture.

```sh
python -I scripts/wake/offline_smoke.py tests/fixtures/dodaios-wake.npz
python -I scripts/wake/evaluate.py wake-run/test.npz --minutes 60
```

## Held-out evaluation

Each condition contains 384 target utterances, 320
similar-word negatives and 160 unrelated negatives.

| Test voice | Clean detections | Detections with 10 dB noise |
| --- | ---: | ---: |
| m6 | 96/96 | 89/96 |
| f5 | 96/96 | 95/96 |
| croak | 96/96 | 95/96 |
| whisper | 0/96 | 2/96 |
| All | 288/384 (75.0%) | 281/384 (73.2%) |

| Negative set | Clean false activations | False activations with 10 dB noise |
| --- | ---: | ---: |
| Similar words | 1/320 (0.31%) | 1/320 (0.31%) |
| Unrelated speech | 0/160 | 0/160 |

The original 0.85 cutoff produced 3 clean and 7 noisy similar-word
activations, with 288 clean and 292 noisy target detections. On the
development split, 0.99 removed all six false activations at the cost of
one clean and eight noisy target detections. The tables report the
subsequent source checkout replay of the test split at 0.99. This replay
measures the detector in isolation. Separate tests simulate speaker echo.

No false activations occurred in a separate hour of continuous generated
background noise. The synthetic whisper variant failed almost entirely.
No test clips were used to fit the model or
adjust its decision threshold.

The same utterances were replayed clean and with additive noise at a
10 dB signal-to-noise ratio. Each clip starts with fresh detector state.
A hit means at least one confirmed activation anywhere in the clip.
The continuous stream rotates through broadband noise, low-pass noise
with hum, clicks and modulated tones. It uses the two-second cooldown
in audio time. A short synthetic run cannot establish a household
false-activation rate. Variants from one synthesizer are correlated and
do not represent individual human speakers. Microphones, accents, natural
speech and real rooms remain unvalidated. Testing with human voices
would require separately consented data.

## Provenance and redistribution

- The prompt lists, procedural noise, augmentation logic, architecture,
  training code, CI clips and trained parameters originate in this change.
  They are distributed with Dodaios under the repository's
  [Apache License 2.0](../../LICENSE), to the extent rights apply.
  Commercial use and distribution are permitted. Retain the license and
  applicable notices and mark modified files. No trademark grant is implied.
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
  (BSD-3-Clause) resamples the training audio and
  [PyTorch](https://github.com/pytorch/pytorch/blob/v2.6.0/LICENSE)
  (BSD-style) trains the network. These two tools are unnecessary for
  detection. The licenses allow commercial use and redistribution with
  their respective copyright, permission and disclaimer notices. Retain
  bundled library notices when redistributing binaries and respect the
  BSD non-endorsement conditions. The model contains none of those binaries.
