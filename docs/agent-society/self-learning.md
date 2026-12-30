# How an agent's chat is reviewed

Code: `dodaios/society/review.py`, `review_cadence.py`, `review_queue.py`, `learning.py`,
`skill_lifecycle.py` and `seat_brain.py`. This review reads the chats of created agents.
The assistant learns in a loop of its own ([Dodaios' self-learning loop](../dodaios-learning.md)),
and every other agent is archived when the app starts, so on most installs this review has
nothing to do. All loops on one page: [the learning book](../learning-book.md).

## When

The person's turns collect in a window per chat. The window is reviewed as a whole

- when the person says something to learn from: "remember", a lasting language choice, a
  correction or frustration. Patterns find this, no model;
- after 6 turns of the person or 8 tool steps;
- on the next turn once the window is older than 12 hours. There is no timer, so an idle
  agent costs nothing.

Turns started by the assistant, another agent or a routine are reviewed one by one.
A meeting contribution is never reviewed.

## What a review may write

A change needs an exact quote from a source of the right kind: the person's own words for a
preference, a successful tool result for a procedure. The agent's own prose proves nothing.
A correction is the strongest signal. Failures the person can fix, "tool X does not work"
and one-off stories are not kept. Entries go into the [notebooks](memory-house.md).

A procedure becomes a private skill of that agent, always as a draft. It grants no
permission: each action in it still needs its own. A skill unused for 14 days is `stale`.
After 30 days it is `archived` and left out of the agent's briefing, never deleted, and
active again once it runs.

## Which model, and how often

A review runs on exactly the provider, model and sign-in of that agent's chat. No other
provider or key is asked. A review whose seat keeps failing is tried four times in total,
with growing pauses, then dropped with one log line. The count is stored with the review, so
a restart does not add calls.

Parts of the review rules and the skill lifecycle are adapted from an MIT-licensed project;
each file carries a header, and the list is in `third_party/hermes-agent/`.

Tests: `tests/unit/society/test_learning.py`, `tests/unit/society/test_learning_loop_v2.py`.
