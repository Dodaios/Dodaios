# The node yardstick

Whether the nodes the assistant makes got better is judged with the eyes, on the
same requests every time. The yardstick builds a fixed set of requests the way
the assistant's own chat builds a node, keeps what was made and draws it. Two
rounds side by side are the before and after of a change.

Use it for a change that is meant to move what a node looks like or how it is
built: the `node` tool's answers, a type's guide or renderer, the lines beside
the person's message, a builder that works in the background.

## What a round is

Ten requests in `tests/fixtures/node_quality/requests.json`: a pitch deck, a
quarterly report, a launch plan, a comparison, a budget sheet, an analysis, a
decision document, a product sheet, workshop slides, and one loose sentence that
asks for "a short presentation". Some bring their material, some do not, half
are German and half English. Companies, people and figures are invented.

A request is never changed once rounds exist: its earlier results would no
longer compare. Add a new one instead.

## What a build is made of

| Part | Where it comes from |
|---|---|
| The instructions | The system prompt of a recorded turn of the assistant (`--turns`, the newest row of `lead_turns.db`, read from a copy) or a file (`--system`) |
| The message | Built as the chat builds it (`dodaios_harness.lead_message`): the request, the lines beside it, the reply language |
| The tool list | The running app's own list for the assistant's chat, written to a file by `tools` |
| The `node` tool | The code under test (`--code`), on a store of its own inside the round's folder |
| Every other tool | Listed, never run: a call is answered with "not available in this run" |
| Model and effort | Those of the recorded turn, unless `--model` and `--effort` say otherwise |

Nothing in a build reaches the person's apps, accounts or node library. The
build's CLI has no file-changing tools and works in an empty folder.

## Running it

```bash
# once: the assistant's tool list (the app must be running)
python scripts/bench/node_yardstick.py tools --session <assistant chat id> --out tools.json

# a round with the code of a checkout
python scripts/bench/node_yardstick.py build --out rounds/before \
    --tools tools.json --turns <data dir>/lead_turns.db --code <checkout before>
python scripts/bench/node_yardstick.py build --out rounds/after \
    --tools tools.json --turns <data dir>/lead_turns.db --code <checkout after>

# the page with both rounds side by side
python scripts/bench/node_yardstick.py sheet rounds/before rounds/after --out sheet.html
```

`--only pitch-deck,loose-deck` builds a part of the set. A round's folder keeps,
per request, the CLI's stream (`stream.jsonl`), the node calls (`calls.jsonl`),
the store, the pictures and a summary (`result.json`).

## What the sheet shows

Per request and round: how long the build took, how many `node` calls it made,
how often it looked at its own pictures, how many thinking blocks the stream
held, what the turn cost in plan usage, and every node as the pictures the
`look` operation draws (a deck four slides to a picture, a page from the top).
A node with empty places is named as such (`dodaios/nodes/gaps.py`).

The numbers explain a picture; they are not the verdict. A build that took
longer and looks the same is not better.

## Cost and limits

- **A round is real plan usage:** one whole turn per request on the assistant's
  model. Run a round for a change, never in a loop. A build refuses to start
  when an API key is in the environment, because that key would be billed per
  token.
- **One CLI so far.** The build starts the assistant's turn on Claude Code. A
  round on another runner needs that runner's own start.
- **No material from outside.** Web search and the person's apps do not run, so
  a request has to carry its facts. What a build makes of real research is not
  measured here.
- **A new conversation.** The person's assistant works in one long conversation;
  a build starts fresh with the same instructions. Habits of the long
  conversation do not show.
- **The recorded instructions hold the person's own memory.** A round's folder
  therefore stays on the machine; keep it out of the repository.
