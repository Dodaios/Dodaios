---
schema_version: "1"
name: cli-colab
version: "1.0.0"
description: |
  Run code on a rented Google Colab machine (GPU, TPU or a clean Linux box)
  through the connected colab CLI (the cli_colab tool). Paid from the Colab
  units of the person's Google AI plan. Check the units first, name the
  accelerator and stop every machine.
when_to_use: >-
  Use when a job needs a GPU or TPU this computer does not have, would block it
  for a long time, or should run on a clean Linux machine, and colab is
  connected. Also to see the units left or to stop a machine.
category: meta
tags: [colab, google colab, gpu, tpu, notebook, training, fine-tuning, benchmark, cuda, recheneinheiten, trainieren, entrenar, treinar] # i18n-allow: search vocabulary
author: builtin
license: Apache-2.0
requires_tools: [cli_colab]
risk_policy:
  default_tier: ask
---

# Google Colab through the colab CLI

## Rules

- **Units are the person's money.** Run `colab usage` first and name the
  accelerator and a rough duration in the question that asks to start. The
  smallest that does the job: CPU, then T4, then L4, then A100.
- **Prefer `colab run`.** It rents a machine, runs one script and gives the
  machine back, also after an error.
- **Stop what you start.** After `colab new`, finish with `colab stop -s NAME`
  and check with `colab sessions` that nothing is left.
- **Files on the machine are gone when it stops.** Download results first.
- **Nothing interactive.** Never `colab repl`, `colab drivemount`, `colab auth`
  or `colab ssh` without `-- COMMAND`; they wait for a terminal.
- **No permanent servers.** Google allows computing on Colab, not hosting a web
  service there.
- Say so when Google refuses an accelerator; availability is not guaranteed.

## One script

```bash
colab usage
colab run --gpu T4 train.py --epochs 3
```

A long job needs a matching `timeout_s` on the tool call (the default is 60 s).

## Several steps on one machine

```bash
colab new -s trainer --gpu T4
colab install -s trainer torch
colab exec -s trainer -f train.py
colab download -s trainer /content/model.bin ./model.bin
colab stop -s trainer
```

A coding agent with a shell of its own uses the same commands there.
