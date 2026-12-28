---
title: "Use Local AI Providers"
slug: local-ai-providers
summary: Run chat and speech on your own machine, or connect a trusted self-hosted server, without making cloud access mandatory.
section: "Personalize and connect"
section_order: 3
order: 7
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [providers, local-ai, ollama, speech-recognition, text-to-speech, privacy, self-hosting]
related: [providers-and-api-keys, dictation, voice-conversations]
---

Local AI can keep the Brain, speech recognition, or spoken voice on hardware
you control. Make one part local first, then add the others when ready.

## Before You Start

- Open **Settings > API Keys**; no settings-file editing is needed. Local
  speech recognition serves Dictation and is set up under **Voice > API Keys**.
  Voice conversations run on a realtime provider; only the experimental
  **Local voice** entry on the **Live calls** tab keeps a call on your hardware.
- Keep the app open during installation and leave extra disk space.
- Treat a model on another computer as self-hosted, not offline. Your text or
  audio still crosses the network to that computer.

## Choose the Right Local Option

| Choice | Purpose | Practical tradeoff | API key |
|---|---|---|---|
| **Ollama (local)** | Brain on this computer or another Ollama host | Size and speed depend on the downloaded model; larger models need more memory | None |
| **Local server (OpenAI-compatible)** | Brain through llama.cpp, vLLM, LM Studio, Hugging Face Transformers Serve, TGI, or a compatible server | Hardware use belongs to the computer running that server | Only if its administrator requires one |
| **Whisper (on this machine)** | Multilingual speech recognition with large-v3 | About 3 GB; best local accuracy here, but slower without a suitable GPU | None |
| **Nemotron (on this machine)** | Streaming recognition in 40 languages | About 690 MB; designed to run several times faster than real time on a CPU | None |
| **Parakeet (on this machine)** | One-pass recognition in 25 European languages, with punctuation | About 490 MB; reads a recording many times faster than real time on a CPU | None |
| **Piper (on this machine)** | Read-aloud voice in English, German, Spanish, European Portuguese, or French | About 340 MB; faster than real time on CPU, but fewer and less natural voices than hosted services | None |

Sizes are estimates. Choose Nemotron for lower delay and Whisper for accuracy.
Dictation uses Parakeet by itself once it is downloaded: as the stand-in
behind a hosted provider, or as the recognizer when no key is saved.
Windows, macOS, and Linux can use compatible local packages. A GPU can
speed up Whisper or a Brain model, but is not required for Nemotron, Parakeet
or Piper.

## Connect a Local Brain

### Ollama

**One click:** select **Use a free local model** in the setup window's
Connect step or in the chat's model picker on the Ollama page. The app reads this computer's graphics memory and RAM, installs
Ollama if it is missing, starts it, downloads the model that fits (or uses a
suitable one you already have), and makes it the Brain. A progress bar shows
the download. If the download stops, **Try again** continues where it
stopped.

To set it up by hand instead:

1. Install and start Ollama.
2. Open **Settings > API Keys > Agents** and select **On this computer** at the
   end of the list. Ollama and the compatible server each have their own section
   there.
3. Keep the default **Server URL** for this computer, or enter a trusted
   Ollama host and select **Save**.
4. Open **Download models** to get a model without leaving the app. The list
   shows sizes and marks what suits this computer best. Any other model name from
   Ollama's library can be searched or entered directly. A download runs in the
   background and reports progress.
5. Choose **Test** beside **Connection**, then **Make default** to send new
   agent tasks there. To chat with a downloaded model, pick it in the model
   picker of the message box.

If no model is selected, the app can choose the smallest suitable download. A
text-only model cannot gain unsupported tools or vision: for screen questions
and images, download a model marked as seeing images. The memory note is
advice, not a limit — a graphics card can run a model the note calls tight.

### Another OpenAI-compatible server

1. Start llama.cpp, vLLM, LM Studio, Hugging Face Transformers Serve, TGI, or
   another compatible server and load one model there.
2. In the same place, find **Local server (OpenAI-compatible)**, enter its
   **Server URL**, and select **Save**. The app normalizes a copied `/v1` ending.
3. Leave the optional key empty unless that server requires one. If required,
   enter it only in this section.
4. Choose **Test** beside **Connection**, then **Make default**.

Generic image support is treated as unknown. Use capable Ollama or a hosted
provider for images; tools still depend on the loaded model.

### Recommended llama.cpp preset

For a machine with about 12 GB or more of usable GPU memory, the current
balanced preset is Google's instruction-tuned Gemma 4 12B QAT Q4_0. It is
about 7.2 GB, so it leaves room for context instead of spilling model weights
to system memory. Install the current llama.cpp release:

```powershell
winget install --id ggml.llamacpp --exact
```

On macOS or Linux, use the current package from your package manager or the
official llama.cpp installer. Then start the same OpenAI-compatible endpoint
on every platform:

```text
llama-server -hf google/gemma-4-12B-it-qat-q4_0-gguf:Q4_0 --host 127.0.0.1 --port 8080 --ctx-size 32768 --parallel 1 -ngl 99 --flash-attn on --jinja --alias gemma-4-12b-it-qat-q4_0
```

In **Local server (OpenAI-compatible)**, use
`http://127.0.0.1:8080` and model `gemma-4-12b-it-qat-q4_0`. The matching
optional block ships in `docs/examples/dodaios.toml.example`; the cloud provider remains the
fresh-install default. Users with enough memory can instead serve
`ggml-org/Qwen3.6-35B-A3B-GGUF:Q4_K_M`, but its model file alone is about
20.4 GB, so it is not the right preset for a 16 GB GPU. On a 16 GB card, keep
the single llama.cpp slot above and budget any co-resident Ollama profile
explicitly. If inference becomes unstable, inspect `ollama ps` and stop
unrelated runners with `ollama stop <model>`; unbounded contexts can exhaust
VRAM even when the model weights appear to fit.

## Install Local Speech

1. Open **Voice > API Keys** and find Whisper, Nemotron, or Parakeet under
   **Speech to text**.
2. Select **Install**. The app remains usable while it works.
3. When the row shows **On this computer**, select **Use**.

The row probes the engine and model separately, so incomplete files are not
called ready. A second click joins the same installation. After an error,
check its message and disk space, then select **Try again**.

The app currently has no page that installs or selects the read-aloud voice. If
Piper is already installed, ask your assistant to switch the voice to Piper.

## Privacy, Fallbacks, and Removal

“Local” describes one model call; it is not an app-wide offline switch.

- Local Voice Input keeps transcription on the device. A failed local
  recognizer does not silently upload the recording merely to recover.
- Ollama prompts stay on the selected computer or self-hosted host. Web, MCP,
  plugin, and Computer Use tools can still contact outside services.
- Piper creates audio locally, but the text it reads may come from a hosted
  Brain.
- A voice conversation sends its audio to the selected realtime provider.
  Local recognition and Piper do not take part in calls.
- Dictation's automatic wording choice stays local with local recognition. An
  explicitly selected cloud polish or translation provider can receive text.
- A failed local Brain moves quickly to another ready provider family. If that
  fallback is hosted, the request may leave the device. Ollama is therefore
  not an airplane-mode setting.

Review every selected provider, including live calls, agents, and wording, before
calling a workflow fully local.

Weak laptops can use a trusted server. Headless hosts can serve text,
but cannot offer normal voice without desktop audio devices.

To stop using a model, first activate and test another provider. Remove
server-managed models through that server's manager, never during a request.
The app currently has no one-model removal action for Whisper, Nemotron, or
Piper. Leave them after switching; do not delete runtime folders behind the
running app.

## How It Fits Together

| Feature | Relationship | Boundary to remember |
|---|---|---|
| **Dictation** | Parakeet, Whisper or Nemotron turns speech into text locally. | Polish and translation have a separate local or cloud choice. |
| **Voice conversations** | Calls run on one realtime provider. | Local recognition and Piper are not used in calls; only the experimental Local voice entry keeps a call local. |
| **API Keys & Providers** | Shows installed models, server address, and test. | Making one category local does not change the others. |
| **Privacy and local data** | Local inference reduces data sent to model vendors. | History, connected sources, tools, and LAN servers keep their own storage and network rules. |

## Check That It Works

1. Test the local model, pick it in the message box, then send a short message.
2. Dictate one sentence and check its raw Dictation history.
3. With Piper as the read-aloud voice, have one answer read aloud.

Test each path separately. A working Brain does not prove that speech or
tools are local.

## Troubleshooting

| What you see | Likely cause | What to do |
|---|---|---|
| Engine installed, model not ready | Missing or incomplete model files | Keep the app open, check space and the error, then select **Try again**. |
| Ollama test reports no model | Ollama is running with no downloaded model | Get one under **Download models**, then retest. |
| Ollama reports "dictation polish: No answer within 8s" | The optional wording test uses a separate model (`qwen3.5:4b` by default), not the chat model | Run `ollama pull qwen3.5:4b`, or choose an installed dictation polish model, then test again. |
| Whisper downloads, but readiness reports missing files | Older readiness checks also expected repository metadata | Update to a release containing [the readiness fix](https://github.com/Dodaios/Dodaios/pull/841). On older versions, use [the full-snapshot workaround](https://github.com/Dodaios/Dodaios/issues/835) in Dodaios's Python environment, then reopen the app. |
| Self-hosted server is unreachable | Stopped server, wrong address, or blocked network | Restart it, copy its address, select **Save**, and retest. |
| Chat works, but an action or image fails | The model lacks tools or vision | Choose a capable Ollama model or another suitable provider. |
| Replies are very slow | The model is too large for available memory or compute | Choose a smaller Brain, use Nemotron for faster speech, or move the server. |
| Local speech is active but a call does not use it | Calls always run on the selected realtime provider | Use local recognition for Dictation; for a local call, pick the experimental **Local voice** entry under **Live calls**. |
| You still see network use | Another slot, fallback, tool, or wording choice is hosted | Review all selected providers and test the exact feature again. |

## Next Steps

- Read [Providers and API Keys](providers-and-api-keys) for capabilities and
  cross-family fallback.
- Set up [Dictation](dictation) or [Voice Conversations](voice-conversations).
- Review [Privacy and Local Data](privacy-and-local-data) before treating a
  workflow as offline.
