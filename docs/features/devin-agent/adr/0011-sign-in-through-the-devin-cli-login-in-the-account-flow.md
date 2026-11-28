---
status: Accepted
owner: "GVRO"
reviewers: ["Tech Lead", "Security Lead"]
updated_at: "2026-11-28"
feature_size: "L"
ticket: "none"
---

# 0011 — Sign in through the Devin CLI login in the account flow

- **Status:** Accepted
- **Date:** 2026-11-28
- **Deciders:** GVRO (owner) with the agent, during the design walk on 2026-11-28

## Context

Both entries need the Devin sign-in. The CLI offers `devin auth login` (browser) with `--force-manual-token-flow` for a computer with no browser, and `devin auth status`; ACP also advertises a `devin-browser` method. Dodaios already runs CLI logins from Settings, scans their output for the sign-in address, and accepts a pasted code on a server with no screen.

## Decision drivers

- Owner decision: the Devin sign-in, never an API key.
- Spec AC-01, AC-19, AC-19b: connect from the app, headless token paste, the token never shown or stored, only settings-allowed people change it.

## Considered options

1. **The existing account login flow running `devin auth login`** (manual token flow on a server with no screen), the token written to the CLI's stdin only, the state read with `devin auth status`.
2. **ACP `authenticate` with `devin-browser`** — needs a running ACP process just to sign in, and gives no documented headless path.

## Decision outcome

**Chosen:** The existing login flow with the CLI's own command. It already handles the browser and the pasted code, and keeps the credential in the Devin CLI's store.

## Consequences

**Positive**
- Dodaios stores no Devin credential.

**Negative**
- Reading the account name depends on the text `devin auth status` prints; a parse failure shows the entry as connected without a name.

**Neutral**
- One sign-in serves the whole computer account, which the entries state (AC-19b).

## Links

- Spec: [spec.md](../spec.md)
- SAD: [sad.md](../sad.md) §3, §4
