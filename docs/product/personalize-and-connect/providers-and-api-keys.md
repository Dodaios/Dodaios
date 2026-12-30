---
title: "Providers and API Keys"
slug: providers-and-api-keys
summary: Connect cloud services or local models to each assistant capability, then verify what is actually ready.
section: "Personalize and connect"
section_order: 3
order: 1
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [providers, api-keys, models, capabilities, fallback, connections]
related: [local-ai-providers, dictation, credentials-and-secrets, jarvis-agents]
---

Use **API Keys & Providers** to decide what powers chat, speech, Computer Use,
Realtime voice, and background Agents. Each capability has its own selection,
so one provider does not have to run everything.

The lists in the live app are the current provider catalog. Providers, models,
voices, prices, and account rules change; use this guide to understand the
choices rather than as a permanent list of every available service.

## Before You Start

- Get credentials only from the provider's official dashboard, linked beside its
  key field. A consumer subscription and API billing may be separate products.
- Check pricing, regional availability, model access, and usage limits. A live
  **Test** makes a small real request and may be billable.
- Decide which data may leave the computer. Hosted speech recognition receives
  audio, hosted text models receive prompts or transcripts, and hosted voices
  receive the text they speak.

> [!warning] Never put a key, token, password, service-account file, or recovery
> code in chat, voice input, a task, a screenshot, documentation, or
> `dodaios.toml`. Enter it only in the matching credential field.

## Understand the Provider Areas

Open **Settings > API Keys**. The page is titled **API Keys & Providers** and has
two tabs. Speech recognition has its own page, because Dictation uses it.

| Area | Where | What it powers |
|---|---|---|
| **Agents** | **Settings > API Keys > Agents** | Every company your agents may run on, with its key or subscription, its models, and a switch. Any number can be on at once. |
| **Live calls** | **Settings > API Keys > Live calls** | Every voice call: one live model that listens and speaks. Model and voice are selected together. |
| Chat model | The model picker in the message box | Answers in the conversation with your assistant. |
| **Speech to text** and **Wording** | **Voice > API Keys** | Dictation: recognition, and the optional cleanup of its text. |
| Computer Use and read-aloud voice | No page; ask your assistant, for example "switch the computer use provider to Gemini" | Planning actions from screenshots needs an image-capable model. The read-aloud voice speaks answers and notices outside calls. |

The **Control Key** is below the provider list on the **Agents** tab.

Every call runs on the realtime provider picked under **Live calls**, such as
GPT-Live, Gemini Live, or **xAI Grok Live** (the xAI key, billed per minute).
Without a ready one, a call ends and says so.

The line under a provider's name on the **Agents** tab describes its state, not a
guarantee:

| Label | Meaning |
|---|---|
| **API key** | A key is saved. It has not necessarily passed a live request. |
| **Subscription** with an account | The provider's sign-in was found. |
| **Google Cloud project** | Access comes from your signed-in Google Cloud project. |
| **Not signed in** or **Not installed** | The subscription's command-line tool has no login, or is missing. |
| **No key** | No usable credential was found. |
| Red dot | A live check found a problem. Open the provider to read it. |

## Connect a Cloud Provider

1. Open **Settings > API Keys** and select the provider in the list. If it can be
   reached both ways, choose **Subscription** or **API key** beside **Access**.
2. For a key, select **Get a key** and create one in the official provider
   account. For example, an AI Studio key and a Vertex AI credential use
   different Google projects and billing. A key saved under **Google Gemini** may
   be either an AI Studio key or a Vertex AI express-mode key (both may start
   with `AQ.`): the app detects which service issued it and routes every
   capability through the matching endpoint automatically.
3. Paste the value into the key field and select **Save**. It is then masked, and
   the page is told only that a credential exists, never its value.
4. Turn on the switch beside the provider's name so that agents may use it.
   **Make default** beside **Default for new tasks** sends the tasks your
   assistant hands off on its own to this provider.
5. Under **Models**, switch off the models your agents should not be offered.
6. Select **Test** beside **Check the key**. **Works** means the minimal request
   succeeded; it does not prove every tool, language, model, or long-running
   workflow.

On the **Live calls** tab, pick the provider in the **Realtime model** list. Its
key field, model, and voice appear below. Saving a key there tests it right away.
A provider may say it is already covered by your shared key. That is a working
setup, and a dedicated key is optional.

DeepSeek accepts `DEEPSEEK_API_KEY` and supports text and tools in non-thinking mode.

### Google Cloud Vertex AI

Google serves the same Gemini models twice: through an AI Studio account, and
through Google Cloud Vertex AI. Vertex has its own entry for agents, for live
calls, and for speech to text, so an install can hold an AI Studio key and a
Vertex credential side by side and point each capability at the one it should
bill.

Two ways to authenticate, and which one applies depends on your account:

- **A Vertex AI express-mode key** (starts with `AQ.`). Paste it into any Vertex
  entry; they share one credential.
- **A Google Cloud project, with no key at all.** Set `[google]` in
  `dodaios.toml`: `vertex_project` to the project ID that owns the Vertex AI
  API, `vertex_location` to a region, and `service_account_path` only if this
  machine is not already signed in with `gcloud`. Run
  `gcloud auth application-default login` once. Requests are then signed with
  Application Default Credentials.

For an ordinary Cloud project the second path is not the fancy option — it is
the only one. **A Google Cloud API key does not work with Vertex AI**, not even
one created restricted to `aiplatform.googleapis.com`. Vertex answers every
such request with "API keys are not supported by this API. Expected OAuth2
access token or other authentication credentials that assert a principal", and
the realtime socket closes with the same message. The identical key works fine
on the Google Gemini entries, which is what makes the mistake easy to make.

Three more things that bite on a real project:

- **The region.** `global` is where the current Gemini generation lives; named
  regions lag behind, sometimes by a whole generation. An organisation policy
  can block `global` outright (`constraints/gcp.restrictEndpointUsage` with
  `aiplatform.googleapis.com` in its deny list) — the symptom is a 403 on every
  call while the same model works in a region.
- **Realtime uses a different endpoint than everything else.** `global` serves
  no Live session at all, so the voice socket needs a named region even when the
  brain runs on `global`. That is what `[google].vertex_realtime_location` is
  for; leave it empty and Dodaios picks a region and logs which one.
- **The model.** Which models a region serves, and which of them your project is
  allowed to use, are separate gates — a region can list a model your project
  still gets a 404 for. Regions also differ a lot from one another. If a model
  404s, pick another one in the picker.

Two reasons to prefer Vertex over AI Studio: billing lands in your
Cloud project, and the text-to-speech preview model has no daily cap there. AI
Studio caps it at 100 requests a day however you are billed, which is what used
to make the voice go quiet mid-day.

A Vertex key and an AI Studio key can look identical. A key saved under **Google
Vertex AI** always uses Vertex; a key saved under **Google Gemini** goes to the
service that issued it.

### One key per provider

You enter a provider's key once, on whichever page you happen to be on. The
first key saved for a provider family becomes that family's key and serves
every area that uses the provider: agents, live calls, speech, and dictation.
Saving the same key again elsewhere changes nothing.

A genuinely different second key is handled by where you save it:

- On the **Agents** tab, the new key replaces the provider's key everywhere.
- On the **Live calls** tab, the app asks first. **Only here** keeps the new key
  for that area; **Everywhere** replaces the provider's key in every area.
- Under **Voice > API Keys**, the same choice is called **Only here** and
  **Replace everywhere**.

If a feature still holds an older key of its own, the provider's page on the
**Agents** tab lists it under **Separate keys**, and **Use the main key** removes
it.

### Starter plans (first run)

The setup window switches a starter plan on by itself: a
starter plan is live voice plus the thinking model it needs, all on one key.

| Plan | Key | What it sets |
|---|---|---|
| **OpenAI GPT-Live** (recommended) | OpenAI | Brain, tool model, live voice |
| Gemini Live | Gemini | Brain, tool model, live voice |

The moment a plan's key is saved, setup points each part at that key.
Any other Brain key becomes the Brain; calls then need a realtime provider.
Parts that could not be applied are named and can be fixed later here.

A changed chat model applies to the next message. Speech to text applies to the
next dictation. Activating a realtime provider reconnects an active call.

## Use Local Providers

Local providers avoid cloud API billing, but they still need a running engine,
downloaded model, enough storage, and suitable hardware.

- **Ollama** and **Local server (OpenAI-compatible)** share the entry **On this
  computer** at the end of the **Agents** list. The app can install Ollama and
  download models; a compatible server such as llama.cpp, LM Studio, or vLLM
  needs its **Server URL**. Another address sends data to that machine instead.
  A key is optional unless that server requires one.
- **Whisper**, **Nemotron**, and **Parakeet** provide on-device speech to text
  under **Voice > API Keys**. Whisper favors multilingual accuracy with a
  download of roughly 3 GB; Nemotron needs roughly 690 MB and Parakeet roughly
  490 MB.

The speech rows include an in-app **Install** action. Installation runs in the
background while the row reports progress. A row becomes ready only after the
app verifies both the engine and model files on disk. Read
[Local AI Providers](local-ai-providers) for hardware, endpoint, and privacy
tradeoffs.

## Configure Dictation and Agents

**Wording** under **Voice > API Keys** is optional. Recognition works without it.
Choose a wording provider only if you want punctuation, sentence cleanup, or
translation after transcription. A key you already saved for that company
covers it. Automatic wording does not silently select an unavailable local
server; failure leaves the safer unpolished text. See [Dictation](dictation).

Agents run on every provider that is switched on under **Agents**. API keys use
normal provider billing. Subscriptions use installed coding CLIs, currently
including supported OpenAI, Google, Anthropic, and xAI login paths. Install the
CLI, select **Connect**, finish the provider's browser or terminal sign-in, then
select **Test** beside **Check**. A changed default applies to the next task.

**Accounts** on the same page can keep multiple subscription seats for a
supported coding CLI. Give each account a recognizable label and choose the
active one with **Use for new terminals**. These external logins are separate
from API keys and may also be selected inside an Agentic IDE workspace.

**Continue on API keys when subscriptions run out** below the list lets missions
move to your own API key, with a limit per mission and per day. It is off until
you turn it on.

## Replace or Remove Access

Select **Replace**, save the new value, and test again. Replacing a key in the
app does not revoke the old key at the provider; revoke it in the provider
dashboard when rotation requires that.

**Remove key** removes the saved credential slot after you confirm; every feature
that uses it stops. Deleting a slot also
removes that key's line from the project `.env` file and clears it from the
running app's environment. It cannot change a variable that the host sets,
which comes back at the next start, and it does not sign out an external CLI.
Remove a host variable at its source; use **Disconnect** for a subscription
login.

In-app credentials normally go to the operating system's credential store. If
that is unavailable, the app can use its protected local credential file. When
saving or removing a key brings a message that names a file or store,
[Credentials and Secrets](credentials-and-secrets) says what to do. Read it
before rotating or deleting shared access.

## How Provider Fallback Works

Fallback is capability-based and feature-specific. The selected provider is a
preference, not permission to use an unsuitable model.

1. The app resolves a dedicated credential, a compatible shared credential, a
   connected subscription, or a keyless local provider.
2. It filters choices for the required capability, such as tools, images,
   transcription, or speech output.
3. Supported paths can move to another connected provider family after a
   missing key, unavailable service, rate limit, or blocked account.
4. If no eligible choice remains, the feature reports failure instead of
   claiming success.

Fallback never copies credentials, guarantees identical output, or preserves
the same speed, price, privacy boundary, model, or voice. Optional Dictation
wording may simply be skipped. A local endpoint on another computer is local
to your network, not necessarily to this device.

## How It Fits Together

The selected entry supplies the provider, the model or voice, and the access
method; the resolution above picks an eligible runtime from that. Safety and
permission checks still govern what happens after a provider answers.

Changing the chat model does not silently change Computer Use, speech, live
calls, or agents. Configure and verify each capability you plan to rely on.

## Check That It Works

Open **Settings > API Keys > Agents**, select your provider and **Test**, and
confirm **Works**. Then send a short, non-sensitive chat message and confirm an
answer appears.

Test speech to text, live calls, Computer Use, and agent subscriptions
separately: they use different capabilities even on one key.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| A key is saved, but **Test** fails | Access exists, but the account, model, network, or quota rejected the request | Read the result, check the provider account, and try another eligible family. |
| A local provider stays unready | Its engine, model files, or server is unavailable | Use **Install** for local speech, or start the configured Ollama/compatible server and refresh. |
| A provider still looks ready after you removed its key | A shared key, environment value, or CLI login still covers it | Read its status line and remove or disconnect the real source. |
| A speech change seems ignored | The current turn began before the switch | Finish the turn, start a new call, and check the selected provider. |
| A call ends: no realtime voice provider is ready | No realtime provider has a usable key | Test or set one up under **Live calls**. |
| A subscription will not connect | The coding CLI is missing, outdated, or signed out | Install the CLI the page names, reconnect, then run its **Test**. |

## Next Steps

- Read [Local AI Providers](local-ai-providers) before choosing an on-device
  model or network endpoint.
- Use [Dictation](dictation) to decide whether recognition and wording should
  be local or hosted.
- Read [Credentials and Secrets](credentials-and-secrets) before rotating or
  deleting a shared key.
- Open [Background Agents](jarvis-agents) before relying on a subscription
  account or long-running mission.
