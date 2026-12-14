# Live model selection

Open API Keys and the voice provider you use. Settings apply to the next call.

* A new GPT-Live setup suggests the latest verified Sol available to the
  selected account at the requested effort. Saving fixes that exact model.
  When no suitable Sol is available the choice stays empty. A manual selection
  persists across restarts, refreshes and releases until explicitly changed.
* To follow updates instead, choose **Automatic** in the thinking model list. Each automatic
  entry shows both the voice model and the thinking model. Choose the price
  class explicitly. A Sol selection follows Sol releases, an Astra selection
  follows Astra, and a Luna selection follows Luna. Selecting an ordinary
  thinking model restores the fixed voice and thinking choices for that
  billing mode. API and subscription settings are independent.
* For Gemini Live with an AI Studio key, **Provider default** allows verified
  conversational updates. Selecting an ID pins it. Google Cloud has its own
  regional model roster. An older retired pin can be cleared on its card.
* On a Google subscription choose **Automatic (account default)** to use the
  signed-in client's current choice. The fastest preset and any explicit
  model override remain separate. The client manages speech itself.
* The xAI default follows the provider's [voice alias](https://docs.grok.com/developers/model-capabilities/audio/speech-to-speech).
  Local servers and installed models remain under the operator's control.

## What gets refreshed

The selected transport's background warmer checks the relevant catalog at
most once per six hours after a successful refresh. The settings picker also
checks availability. Account selection and saving a subscription choice
request a fresh list. These are metadata requests only. No test call, paid
generation, new key or alternate account is used. A running session keeps
its model choices through tool turns and transport rebuilds.

The API path checks the Live key's [project list](https://developers.openai.com/api/reference/resources/models/methods/list)
and the [Live session](https://developers.openai.com/api/docs/guides/live)
and [Responses](https://developers.openai.com/api/docs/guides/live-delegation)
contracts separately. A subscription uses the selected login's reasoning
list and advertised effort levels. Its voice ID follows the verified
[WebRTC contract](https://github.com/openai/codex/blob/main/codex-rs/core/tests/suite/realtime_conversation.rs).
A listing cannot guarantee quota or permission to create a call.

On AI Studio the [Live model](https://aistudio.google.com/docs/models/gemini-4-live)
runs the function calls directly. The adapter uses blocking calls and the
default conversational mode. Deeper thinking requires a different turn
protocol. [Google Cloud](https://docs.cloud.google.com/gemini/platform/models/gemini/3-8-live)
requires project credentials and a supported region. Its model and the
subscription voice ID require an adapter update for a new endpoint contract.

For new public versions, discovery reads only official model cards matching
strictly numeric public release IDs. It checks endpoint, tools, modalities,
pricing and applicable reasoning or turn settings. Incomplete evidence or a
changed documentation format prevents a promotion. The process caches
results by credential. Before the first successful metadata refresh for a
login or key in this process, automatic calls are unavailable. Offline, an
expired list can retain a previous selection but cannot promote a model.
A fresh list that
withdraws a required model or effort blocks the automatic pair until the
selection can be verified again. Choose an available fixed model in the
same settings to recover.
