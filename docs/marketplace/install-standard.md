# The marketplace install standard

Status: shipped 2026-08-14. Consumer half of the store; the publishing half
lives in [publishing-plan.md](publishing-plan.md).

Every installable community entry — plugin or skill — is offered the same
three ways on its detail page, the pattern comparable stores (ClawHub,
Smithery, LobeHub) converged on, adapted from the npm world to a Python app:

| Surface  | Line                                                          | Who types it |
| -------- | ------------------------------------------------------------- | ------------ |
| `cli`    | `dodaios marketplace install <name>`                           | a terminal with the CLI installed |
| `runner` | `uvx --from dodaios dodaios marketplace install <name>`        | a terminal WITHOUT the CLI — `uvx` resolves the published package into a throwaway environment first |
| `prompt` | `Install the "<name>" plugin from the community marketplace.`  | pasted at the assistant, which runs the `marketplace-install` App Command and asks you to confirm outside Bypass |

## The one-source rule

The three strings are computed in **one** place —
`dodaios/marketplace/install_standard.py` — and flow outward verbatim:

1. `/api/marketplace/community` embeds an `install` block per entry
   (`marketplace_routes.py::_community_payload`).
2. The publishing window renders that block verbatim
   (`frontend/src/components/InstallStandard.tsx`). The install lines in the
   Plugins view come from a client-side mirror, `frontend/src/lib/installStandard.ts`,
   whose exact output `installStandard.test.ts` pins. Change both together.
3. The curated command (`dodaios/cli_ctl/commands/marketplace.py`) is the only
   consumer-side implementation. Renaming or reshaping it requires the same
   change in `install_standard.py`, or the store advertises a command that
   does not exist — the one bug a store is judged on.

Entries that cannot install get **no block** instead of a failing command:
skills without a `raw_url` (manual installs) and plugins whose name collides
with a built-in id.

## Resolution semantics of `dodaios marketplace install <name>`

Pass one name. In an interactive terminal, the CLI looks it up in the
community index (skill, then plugin, agent, and look) and shows the available
entry details before asking for confirmation. `--yes` skips the prompt.
Non-interactive use or `--json` sends the install request directly to the app.
Use `--dry-run` to preview the request without sending it.
`dodaios marketplace remove <name> --yes` removes an installed plugin, skill,
or look. Remove an agent from the Agents section.

## Why `uvx` is the npx equivalent

`npx` runs an npm package's binary without installing it; `uvx` does exactly
that for a PyPI package's entry point. The runner line therefore works on any
OS with `uv` present and no prior install — it fetches the published
`dodaios` package and executes the same curated command against the
locally running app. It deliberately does NOT bypass the app: installs always
go through the running instance's REST routes, so consent, conflict checks
and rollback behave identically on every surface.

## Why the prompt works end to end

The assistant can use the `marketplace-install` App Command. Its confirmation
gate precedes the same REST install operation used by the curated CLI.
