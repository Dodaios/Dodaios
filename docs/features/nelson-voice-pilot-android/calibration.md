# Voice calibration guide

How to measure speaker matching on a consented dataset (T08, NFR-03). The recordings stay on this computer, outside the repository.

## Before you start

- Everyone recorded is an adult who agrees. Use a short id (`s1`, `s2`), not a name.
- Install the model once. This accepts its CC BY 4.0 notice:
  `python scripts/voice_calibration.py install-model --accept-notice`
- Pick a data folder outside the repository, for example `D:\voice-data`.

## Recording plan for one speaker and one language

Each speaker talks naturally, in the language being measured, for about six seconds per prompt.

| Session | Condition | Recordings | Purpose |
|---|---|---|---|
| `enroll` | `quiet` | 5 | the profile (at least 3 are needed) |
| `calibrate` | `quiet`, `noisy`, `tv`, `near`, `far`, `phone` | 5 each | picks the thresholds |
| `holdout` | the same six | 5 each | measures them |
| `holdout` | `replay` | 5 | the voice played back through a speaker and recorded again |

Record on a different day or hour for `calibrate` and `holdout` than for `enroll`: the sessions must be separate.

```
python scripts/voice_calibration.py record --root D:\voice-data --speaker s1 --locale pt --session enroll --condition quiet --count 5 --consent
python scripts/voice_calibration.py record --root D:\voice-data --speaker s1 --locale pt --session calibrate --condition tv --count 5 --consent
```

`--consent` says the speaker agreed. Phone audio (press-to-talk) is copied by hand into `<speaker>/<session>/<locale>/phone/`.

## Measuring

`python scripts/voice_calibration.py analyze --root D:\voice-data --revision <commit>`

It prints the verdict, the chosen thresholds, each error rate with a 95% interval, and what the release still lacks. The full report is written next to the data.

## What the release needs (NFR-03)

Five or more consenting adults in each supported locale, at least 100 genuine and 100 impostor holdout trials per locale, audio in all six conditions, replay trials, false accepts at or below 1% and false rejects at or below 10%. A smaller dataset still gives honest numbers, but the verdict says `TARGET_MET_COVERAGE_UNMET`, which is not release evidence.
