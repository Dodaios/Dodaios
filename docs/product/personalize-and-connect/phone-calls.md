---
title: "Phone Calls"
slug: phone-calls
summary: Connect the optional telephony feature, understand inbound and outbound calls, and keep call credentials private.
section: "Personalize and connect"
section_order: 3
order: 6
diataxis: howto
status: active
owner: maintainers
last_reviewed: 2026-12-28
phase: "-"
audience: end-user
tags: [telephony, phone-calls, voice, contacts, security]
related: [providers-and-api-keys, credentials-and-secrets, safety-and-approvals]
---

Phone Calls connects a Twilio voice number to Dodaios. The numbers you allow can
call it and talk to your assistant, and you can ask it to call a saved contact. It
asks for your approval first, except in Bypass, where nothing asks. Calls run
through the realtime voice provider selected under
**API Keys & Providers > Live calls**, the same one desktop calls use.
The host does not need a microphone or speakers because the audio travels over
the network.

This integration is optional and experimental. Automated tests cover the
routes, audio conversion, and a simulated Media Stream, but the repository has
no recorded live telephone-network sign-off. Test with numbers and recipients
that your account and local rules permit, and keep Chats available as a
fallback.

## Before You Start

You need:

- an installation that includes the optional telephony feature;
- a Twilio Account SID, Auth Token, and voice-capable Twilio number;
- a stable public HTTPS address with a valid certificate and WebSocket support;
- a ready realtime voice provider that can take a phone line. GPT-Live and Gemini
  Live on a personal Google subscription cannot; a call is then refused with the
  reason;
- the phone numbers that may call in, in international format;
- permission to call the intended people, plus any identity, address, caller-ID,
  or destination approval required by Twilio and local rules.

The app currently has no page for the telephony settings. You enter them with
the setup wizard and in the configuration file, as described below. With the
app running, `dodaios telephony status` shows what is set up. When `available`
is `false`, the optional feature is not installed: run
`pip install "dodaios[telephony]"` in Dodaios's Python environment and restart
the app. The one-line desktop installer already includes it.

> [!warning] A telephone number is a public entry point. A valid Twilio
> signature proves that Twilio sent the webhook; it does not prove who the
> human caller is. Only numbers on your allowed list get through, but a
> determined caller can forge a number. Never ask callers to speak credentials.

## Plan for Costs and Public Access

Phone Calls can create charges outside Dodaios.

| Cost or requirement | What to check |
|---|---|
| Telephone number | Number rental, regional inventory, voice capability, and identity or address requirements |
| Calls and Media Streams | Inbound and outbound call rates, Media Streams usage, destination rates, and account credit |
| Public HTTPS address | Hosting or tunnel limits, a valid certificate, and whether the address remains stable |
| Realtime voice service | Usage charges of the selected realtime provider; xAI Grok Live, for example, bills per minute on your xAI account |

Review current terms in each provider dashboard before enabling real calls.
Twilio trial limits and Voice Geographic Permissions can restrict incoming
callers and outbound destinations. Number availability and regulatory
requirements vary by country and number type.

Dodaios accepts telephone numbers only in E.164 form: `+`, the country code,
and the remaining digits without spaces or a local trunk prefix. This syntax
check does not prove that the number belongs to your account, supports Voice,
or can call a particular destination.

The public address is a security boundary. Twilio sends a signed `POST` request
to the voice webhook, then opens a secure WebSocket for the
bidirectional Media Stream. Dodaios checks the signature against the exact
public URL and uses a new secret for that call's media connection.

Twilio supports `wss://` for Media Streams, so the public base URL must use
HTTPS. The proxy or tunnel must pass both the webhook and WebSocket without
rewriting their public scheme, host, or path. Other Dodaios endpoints keep their
normal host and Control Key checks, but exposing the server still increases its
attack surface. Read [Control Key](control-key) before forwarding the Dodaios
port.

These checks protect the network bridge, not the caller's identity. Twilio
carries the call audio and metadata. A hosted realtime voice provider also
processes the conversation audio sent to it.

## Set Up Phone Calls

### 1. Prepare the telephony account

Create the Twilio account, complete its current verification requirements, and
obtain a number whose capabilities include Voice. Check trial restrictions and
Voice Geographic Permissions for every destination you plan to test. Keep the
account dashboard open, but do not copy its credential into chat, voice input,
a task, or a screenshot.

### 2. Make Dodaios reachable over HTTPS

For a short test, start a tunnel to the app's port, for example
`cloudflared tunnel --url http://localhost:47821`, and note the HTTPS address
it prints. On a server, put a reverse proxy with a valid certificate in front of
the same port.

A tunnel's address may change after a restart. A stable server address avoids
repeated webhook changes. A local-only address cannot receive Twilio's webhook
or WebSocket connection.

### 3. Connect the account

1. Run `dodaios --wizard` in a terminal and enter the **Twilio Auth Token** when
   it asks. Dodaios stores it through its credential system. You can also set
   the `TWILIO_AUTH_TOKEN` environment variable. Never write the token into the
   configuration file.
2. Close the app and add the remaining values to the configuration file,
   `dodaios.toml` (`jarvis.toml` on older installs), in the install folder:

   ```toml
   [integrations.twilio]
   enabled = true
   account_sid = "AC..."                # your Account SID
   phone_number = "+49301234567"        # your Twilio number
   allowed_callers = ["+4915112345678"] # numbers that may call in
   public_base_url = "https://dodaios.example.com"
   language_code = "de-DE"
   greeting = ""                        # empty uses the default greeting
   ```

3. Start the app again. The public hostname is added to the server's
   trusted-host list when the server starts.

An empty `allowed_callers` list takes no inbound call. The default greeting
exists in English, German, Spanish, and Portuguese; other language codes get
the English one.

### 4. Point the number at Dodaios

The voice webhook is your public base URL followed by `/api/telephony/voice`;
`dodaios telephony status` prints it as `webhook_url`. In the Twilio number
settings, set the incoming voice webhook to that exact address and set its
method to `POST`.

The public base URL and the provider's webhook address must agree exactly. A
different hostname, path, scheme, or stale tunnel address can make a genuine
callback fail its signature check.

### 5. Test the call

Run `dodaios telephony status`. `configured`, `enabled`, and `auth_token_set`
should be `true`, and `webhook_url` should be the address you gave Twilio. This
does not validate the number, credit, destination permissions, public webhook,
or audio path.

Then dial the number from a phone on your allowed list. A successful inbound
call plays the saved or default greeting, accepts speech, and speaks a reply.
The call ends after a recognized hang-up request, when the caller disconnects,
or when the time limit is reached (10 minutes by default, `max_call_seconds`).
Live interruption behavior has not been signed off on a real call, so let the
first test greeting finish before speaking.

## Inbound and Outbound Calls

| Direction | What starts it | What Dodaios does | Safety point |
|---|---|---|---|
| Inbound | A number on your allowed list dials the connected number; every other caller is hung up on | Validates the Twilio webhook, opens a one-call media connection, and talks through the selected realtime voice provider | Twilio is authenticated, but the human caller is not |
| Outbound by contact | You ask your assistant to call a saved contact | Resolves the contact's primary phone number, requests approval outside Bypass, places the call, and speaks the requested or default opening | The `call-contact` action uses the `ask` safety tier |
| Outbound by CLI | You run `dodaios telephony outbound <number> --yes` | Validates an E.164 destination and asks Twilio to place the call | This skips contact lookup but still requires complete, enabled telephony setup |

The desktop app does not provide a general-purpose dial pad. For the normal app
flow, save a contact with a phone number, then ask your assistant to call that
person. If the contact or number is missing, telephony is disabled, approval
is declined, or Twilio rejects the destination, Dodaios does not dial.

## How It Fits Together

| Related feature | Relationship to Phone Calls |
|---|---|
| [Providers and API Keys](providers-and-api-keys) | Telephony has its own account connection, while each call also needs a ready realtime voice provider that can take a phone line. |
| [Credentials and Secrets](credentials-and-secrets) | The Auth Token is saved through the protected credential path and is never shown again. Account identifiers, telephone numbers, and call details are still private data even when they are not passwords. |
| [Profile and Contacts](profile-and-contacts) | Outbound requests resolve a saved contact by name or alias and use that contact's primary phone number. Telephony does not create missing contacts automatically. |
| [Languages and Voices](languages-and-voices) | The call uses the selected realtime provider and its voice. The telephony language code controls phone-specific phrases in English, German, Spanish, and Portuguese. |
| [Safety and Approvals](safety-and-approvals) | A contact-based outbound call requires approval, except in Bypass, where nothing asks. Actions requested during an inbound call keep their own safety tier and may wait for approval in the app. A telephone call grants no extra permission. Dodaios asks for a spoken approval in fixed words of its own, and only a plain yes after the end of the question counts. On a call Dodaios places, the person who answers can run nothing, approve nothing and is given none of your notes. |
| [Transcription](sessions-and-run-inspector) | Each telephone call gets isolated conversational context, separate from desktop chats and voice sessions. The app's list of recent calls is temporary. What was said on a call, also by other people, stays on this computer as text. The record of voice sessions drops it when the app starts after 30 days; that is the default and can be changed. The call record `live.sqlite3` in the app user-data folder keeps it without a time limit, and the app has no button to delete it yet. The daily event files of the [Flight Recorder](privacy-and-local-data), in the folder `flight_recorder` of the installation data folder, hold the words as well, also without a time limit and without a button. The chat with your assistant gets a short recap of each call and, when you called Dodaios yourself, the words too; they stay as long as that chat does. |

The phone transport is Twilio-only; there is no automatic fallback to another
telephony service. If telephony is disabled,
inbound callbacks are ended and outbound requests do not dial. When no
realtime voice provider that can take a phone line is ready, Twilio tells the
caller so and the call ends; it never falls back to another kind of voice.

The network-audio path has no desktop audio-hardware dependency and is intended
to run on Windows, macOS, Linux, and a headless server. A minimal headless
install may need the telephony extra. Live account, carrier,
and regional behavior still needs testing on your installation.

## Check That It Works

The steps below are a test procedure for your installation, not evidence that
the integration has already been verified on every host or account.

1. Save the configuration file and restart Dodaios.
2. Run `dodaios telephony status` and confirm that telephony is available,
   configured, and enabled.
3. Under **Settings > API Keys > Live calls**, select **Test** on the realtime
   provider the call will use.
4. Place one permitted inbound test call, wait for the greeting, say a short
   request, and listen for a relevant spoken reply.
5. If you need outbound calling, ask your assistant to call a permitted saved contact,
   review the confirmation (in Bypass there is none), and approve only the intended call.

If it succeeds, the final call verifies the public call address and live audio
connection on your installation. The status alone cannot prove that an outside
caller can reach Dodaios.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| `available` is `false` | This installation does not include the optional phone integration | Install the telephony extra, then restart Dodaios |
| `configured` is `false` | The Account SID, the phone number, or the Auth Token is missing | Recheck `[integrations.twilio]` and run `dodaios --wizard` for the token |
| Twilio says the assistant cannot talk on the phone right now | No realtime voice provider that can take a phone line is ready | Set up or test a realtime provider under **Settings > API Keys > Live calls**; GPT-Live and Gemini Live on a Google subscription cannot serve a phone line |
| An inbound call ends immediately | The caller's number is not in `allowed_callers`, telephony is disabled, the app was not restarted after a hostname change, the webhook is not exact `POST`, the host is unreachable, or signature validation failed | Add the number, restart Dodaios, copy the webhook again, and verify HTTPS plus WebSocket forwarding without URL rewriting |
| The call connects but has no usable conversation, or uses the wrong fallback language | The media WebSocket or the realtime provider failed, or the phone language code is wrong | Check proxy WebSocket support and provider health; test with `en-US` or `de-DE` |
| Dodaios cannot place an outbound call | The contact or E.164 number is invalid, approval was declined, or Twilio blocked the destination | Check the contact, account credit, trial and geographic permissions, and approve only the intended call; use Twilio's records for durable billing history |

## Next Steps

- Read [Providers and API Keys](providers-and-api-keys) to test the realtime
  voice provider that a phone call uses.
- Read [Credentials and Secrets](credentials-and-secrets) before replacing or
  removing the telephony Auth Token.
- Read [Profile and Contacts](profile-and-contacts) to add a telephone number
  for contact-based outbound calls.
- Read [Safety and Approvals](safety-and-approvals) to decide which actions an
  inbound caller may request and how outbound confirmation works.
