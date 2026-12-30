---
title: "Configuration Reference"
slug: configuration-reference
summary: "Look up supported settings, defaults, environment overrides, and safe configuration-write behavior."
section: "Reference"
section_order: 7
order: 3
diataxis: reference
status: active
owner: maintainers
last_reviewed: 2026-12-30
phase: "-"
audience: end-user
tags: [configuration, settings, defaults, environment, restart, reference]
related: [settings-and-appearance, providers-and-api-keys, credentials-and-secrets, platform-support]
---

Dodaios loads non-secret settings from typed defaults, TOML, an optional
YAML profile, and environment variables. App controls can then update a running
component. A live update survives restart only when persistence succeeds.

Use **Settings**, **API Keys & Providers**, or the feature's setup screen for
normal changes. Reserve files and environment variables for managed deployments
or values without a supported control. Those higher-priority sources can mask
an app-saved value on the next start.

## Choose the Supported Surface

| Surface | Use it for | Important behavior |
|---|---|---|
| **Settings** and feature setup screens | Languages, voice, audio, startup, shortcuts, permission modes, integrations, and appearance | Uses feature-owned routes with field-specific validation and live-apply behavior |
| **API Keys & Providers** | The providers your agents may use, the live-call provider, and the read-aloud voice | Keeps provider selection separate from private credentials and shows only registered provider options |
| Dodaios CLI and dynamic API commands | Headless use and automation | Calls mounted server routes; run `dodaios refresh` if an upgraded route is missing |
| `dodaios config` and `/api/control/config` | Allowlisted scalar settings without a dedicated control | Requires authentication and uses the validating, backed-up config mutation path |
| The configuration file, profile YAML, and `DODAIOS__...` | Managed deployments and advanced settings without a supported control | Bypasses feature-specific option discovery and live-apply logic |

A setting is supported only when the current schema defines it and an installed
feature uses it. A similar source-code name or retained compatibility key does
not prove that it affects behavior.

## Configuration Precedence

At process start, Dodaios resolves ordinary, non-secret settings from lowest to
highest priority:

| Priority | Source | Scope |
|---|---|---|
| 1 | Built-in schema default | Used when no higher source supplies the value |
| 2 | Active configuration file, `dodaios.toml` or `jarvis.toml` | Persistent base for the installation |
| 3 | Selected profile in `<project-folder>/profiles/` | Recursively replaces matching file values; lists are replaced rather than combined |
| 4 | `DODAIOS__SECTION__KEY` environment value | Overrides the matching value for that process |

`DODAIOS_PROFILE` selects a profile before environment settings are applied.
`DODAIOS_CONFIG` selects another configuration file, which is useful on a
read-only installation. They control loading and are not nested settings.
Changing `DODAIOS_CONFIG` does not relocate profiles; a missing profile file
produces no overlay.

The earlier `JARVIS_` spelling of every variable on this page keeps working, as
does `JARVISCTL_` for the command-line client. When both are set to different
values, the `DODAIOS_` one is used and a log line names the variable. A program
that Dodaios starts sees the `JARVIS_` name.

| Location | Resolution |
|---|---|
| Active configuration | Non-blank `DODAIOS_CONFIG`; otherwise `<project-folder>/jarvis.toml` when that file exists, as on older installations; otherwise `<project-folder>/dodaios.toml` |
| Named profiles | `<project-folder>/profiles/<profile>.yaml` |
| Data directory | Non-blank `DODAIOS_DATA_DIR`; otherwise `<project-folder>/data` (`data-dev` for the dev instance) |
| Local credential fallback | `DODAIOS_DATA_DIR/credentials.json` when set; otherwise the writable project data directory, with a per-user fallback such as `%LOCALAPPDATA%\Dodaios` on Windows or `~/.dodaios-data` elsewhere. Older installations keep `%LOCALAPPDATA%\Jarvis` or `~/.jarvis` while that folder exists |

The data directory holds the saved agents, chats, memory and other runtime
state. Pointing `DODAIOS_DATA_DIR` at a different folder starts the app on that
folder's state: a new or empty folder starts without your chats and memory,
while everything in the previous folder stays where it was. Point the variable
back to see it again. Each start logs
`Data directory: <path> (source: JARVIS_DATA_DIR)` or `(source: default)`, and
`GET /api/diagnostics/data-dir` returns the same `path` and `source`.

Nested environment names use two underscores between path segments. For
example, `DODAIOS__UI__LANGUAGE=en` targets the interface language. Common
boolean and numeric forms are converted automatically. Environment overrides
support scalars only; use a supported request, or an advanced file when no
control exists, for lists and objects. Environment changes require a restart.

> [!note] A file edit can appear to have no effect when a profile or environment
> value has higher priority. Some provider choices also have compatibility
> state maintained by the supported app writer. Change those choices in **API
> Keys & Providers** instead of editing their file entries by hand.

## Trace the Value That Wins

When a setting is surprising, compare each layer instead of treating one file
or response as the effective value. First note the value shown by the
feature's current `GET` operation. Then inspect the active TOML path, the
selected profile, and matching `DODAIOS__...` variables in that order. Check
whether the route reports an active component, a pending change, or a required
restart. Finally, verify that the required device, permission, credential, or
optional package is available.

These observations answer different questions. `dodaios config get <path>`
reports the persistent base value, while a feature-specific endpoint may
report the value currently used by a running component. An environment value
can win at startup without changing TOML. Conversely, a live route can update
the running component before the persisted value is used again. Record both
the save result and the apply result when diagnosing a mismatch. Do not paste
credentials or complete environment dumps into bug reports; report only the
source layer, non-secret value, and status fields involved.

## Defaults and Current Values

The installed typed schema defines defaults. Omitting a field uses its default
only when no profile or environment source supplies it. An empty provider or
model field can mean **Automatic** or **Follow the main Brain**, but other
fields reject empty values.

Use the installed app or server for exact values rather than copying a model
name, default, or option from an older document:

| What you need | Current source of truth |
|---|---|
| Current value and selectable options for a dedicated control | The matching app control or its `GET /api/settings/...` operation |
| Provider, model, voice, authentication, and billing choices | The current provider cards under **API Keys & Providers** |
| Mounted server operations | `dodaios api --help`; use `dodaios refresh` after an upgrade |
| Allowlisted scalar config paths and restart metadata | `dodaios config list` or `GET /api/control/allowlist` |
| Persistent base value for one allowlisted path | `dodaios config get <path>`; this reads the active TOML file, not a profile or environment overlay |
| Curated CLI and stable cross-surface actions | [CLI Reference](cli-reference) and [App Command Reference](app-command-reference) |

The schema is a validation boundary, not a catalog of desktop controls. The
generated mutable list contains scalar schema leaves except protected sections;
it excludes lists and maps. OpenAPI lists mounted routes, while App Commands are
a smaller stable catalog. None proves that an optional package, device,
permission, credential, or model capability is available. Provider cards load
models separately because catalogs can change without changing a connection.

## User-Facing Settings Groups

The current product-owned groups are smaller than the full schema.

| Group | Current controls |
|---|---|
| **Settings > Language & app** | Interface, voice-recognition, and reply language; appearance; where links open; launch at login; keeping the computer awake during runs; and remote access |
| **Settings > Voice & wake word** | Volume, audio devices, and wake listening |
| **Settings > Keyboard shortcuts** and **Appshots** | Call, dictation, and capture keys, and whether the assistant may look at your screen |
| **Settings > Trust and privacy** | Permission modes for app actions and new agents, standing rules, and the vault |
| **Settings > API Keys** | Agent providers and the Control Key under **Agents**, the realtime provider and read-aloud voice under **Live calls** |
| **Voice > API Keys** | Voice Input (speech to text) and wording providers for dictation |
| Feature-owned setup | Plugins, channels, and other integration-specific values |

The thinking pause, the on-screen overlay style, and the Tool Model have no
control in the app at the moment.

Safety, security, MCP server, harness, review, memory, marketplace, telemetry,
and startup sections, credentials, and single switches such as
`computer_use.enabled` are protected from the generic Control API. Many other
fields are advanced only. Configuration cannot install a plugin or create a
missing host capability.

## Delegated Coding Checks

The assistant checks the work it delegates to coding threads. By default,
a hard violation or a failing repository check can send a new run back for
a correction. A stored policy may still observe without sending corrections.
The handoff distinguishes what the worker reported, what Dodaios checked
locally, and what CI confirmed.

These advanced settings belong in the active TOML file. Restart Dodaios
after changing them.

| Setting | Default | Effect |
|---|---|---|
| `[briefs] check` | `"revise"` | Return an unclear, risky or conflicting order to its writer once. Use `"note"` to record concerns without delaying the order or `"off"` to skip brief review. |
| `[rsi] review` | `"triggered"` | Request a second opinion on selected changes. A signed-in subscription can use plan quota and receive the brief, relevant project decisions, check results and diff. Use `"off"` to disable these reviews. |
| `[rsi] review_paid` | `false` | Allow a review to use a paid API key only when set to `true`. |
| `[rsi] local_check_repos` | `[]` | List resolved absolute paths of individual checkouts where Dodaios may run eligible pytest commands when CI is unavailable. A separate worktree needs its own entry. |
| `[rsi] worktree_per_run` | `false` | Request a separate Git worktree for each new delegated thread. Even with this off, a parallel order can get a worktree to protect another thread's edits. |
| `[rsi] shared_checkout_repos` | `[]` | Keep matching repositories in their project folder. Use repository identities such as `github.com/example/project`. Conflicting orders may need to run in sequence. |

**Trust only checkouts whose code you are willing to run.** Pytest
executes project code, including new edits, with your operating system
permissions. With an empty list, a declared Ruff check can still run in
read-only mode with isolated settings. No dependencies are installed.
A local check never establishes that CI passed.

## Apply and Restart Behavior

The response from the exact route you called is more reliable than a general
restart rule. Dedicated settings and provider routes may return these fields:

| Result field | Meaning |
|---|---|
| `persisted` | `true` confirms the write; `false` can also mean persistence was not requested |
| `applied_live` or `live_switched` | The named running component accepted the change |
| `restart_required` or `requires_restart` | The route expects a restart before full activation |
| `session_restarted` | The route reconnected an active voice session for the new selection |

A missing field makes no promise. The generic config route instead returns
`applied`, `needs_confirmation`, `requires_restart`, and `backup_path`. Safe
changes can apply immediately; ask-tier changes wait for confirmation.

Typical timing is:

| Timing | Common examples |
|---|---|
| **Immediately when running** | Interface language, volume, sound effects, supported audio-device swaps, and several Bar controls |
| **Next message** | Reply-language policy, System Prompt, and assistant instructions |
| **Next call or reconnect** | A realtime provider, model, or voice change reconnects an active call or applies to the next one; STT changes apply to the next dictation; the read-aloud voice can switch live when it is running |
| **Next action or mission** | Tool Model and Dodaios-Agent provider choices are resolved for new work |
| **After restart** | Environment overrides, route-reported restart changes, and values saved while their component was unavailable |

A live change without successful persistence can revert at the next start. A
headless host can also persist a desktop choice without applying it there.

## Validation, Writes, and Recovery

Do not hand-edit a value when the app or CLI controls it. The two supported TOML
write paths have different guarantees.

Dedicated routes validate requests and use the runtime writer for targeted
patches. It preserves TOML comments, formatting, and an existing UTF-8
byte-order mark; serializes in-process writes; flushes a unique sibling
temporary file; and replaces the target atomically. It retries short-lived
sharing errors and can create a missing active config file. Provider changes
may also reconcile related model, voice, or compatibility values.

The generic `/api/control/config` path accepts only mutable scalar fields. It
rejects protected or unknown paths, validates the full config, backs it up,
writes atomically, reload-tests, rolls back on failure, emits a config event,
and audits the result. It needs an existing readable config file. Use `dodaios
config list` for its allowlist and restart metadata.

Direct TOML or profile edits are only for advanced values without a control.
They lack route checks, live apply, compatibility updates, and Control API
rollback. Avoid concurrent writers, keep a known-good copy, use UTF-8, and
verify after restarting. Restore the copy if an edit prevents startup.

## Credentials Are Separate

API keys, tokens, passwords, and private connection material are not ordinary
configuration values and must never be placed in the configuration file, a profile,
documentation, chat, or voice input. Save them only in the feature's protected
field or sign-in flow. A login in a provider's server address is ignored, except
for self-hosted models.

Credential lookup uses the operating-system store when usable, then an operator
environment value, `.env` compatibility, and a permission-restricted file
fallback. A newer fallback can supersede a stale platform copy during recovery.
This keeps headless in-app setup usable, but Dodaios does not encrypt the file.
See [Credentials and Secrets](credentials-and-secrets) for recovery details.

The nested `DODAIOS__...` variables described above are for non-secret settings.
Provider credentials use their documented credential names and protected
storage flow; do not derive or guess one from a configuration field.

## Cross-Platform and Headless Behavior

The same loader and REST application run on Windows, macOS, Linux, and headless
servers. Applying a value still depends on host capabilities:

- A graphical overlay or login-startup preference can be saved on a headless
  host but cannot create a desktop session.
- Audio and wake controls need devices, permissions, and optional speech
  components. A preference cannot override an operating-system denial.
- A saved value cannot install an optional component. Check feature status
  before assuming it can run.
- On a read-only deployment, point `DODAIOS_CONFIG` at a writable persistent
  location. Its parent directory must also be writable so same-directory
  temporary files and Control API backups can be created.
- Put `DODAIOS_DATA_DIR` on private, persistent storage when credential fallback
  is needed.

See [Platform Support](platform-support) for the capability matrix. Read the
exact route's `available`, `supported`, or apply status; fields vary by route.

## How It Fits Together

1. Dodaios loads schema defaults, active TOML, the selected profile, and nested
   environment overrides.
2. Registries, credentials, permissions, and host probes determine what is
   usable.
3. Product controls use dedicated routes; advanced scalars can use the
   authenticated mutable-config route.
4. The route validates, persists when requested, and applies at supported
   timing, then reports live, pending, or restart state.
5. Credentials remain on the separate secret-storage path.

Read [CLI Reference](cli-reference) for command discovery and persistence
flags, or [Control API Reference](control-api-reference) for authentication,
OpenAPI discovery, and response behavior. Both surfaces reach the same server
that backs the desktop controls.

## Check That It Works

On a desktop, open **Settings > Language & app**, note the interface language, and
choose another supported language. Labels should change immediately. Quit and
reopen the app, and confirm the selection again. Wait for active missions to
finish first, then restore the original language.

This checks live update, persistence, and next-start loading. A reverted value
points to the save result or a higher-priority source.

Headlessly, record `dodaios config language get`, set another supported code with
`dodaios config language set` and persistence enabled, then read it before and
after restart. Restore the original value. Do not test a desktop-only setting.

## Troubleshooting

| What you see | What it usually means | What to do |
|---|---|---|
| A change works now but returns after restart | The live update succeeded but persistence failed, or a profile/environment value won at boot | Check `persisted`, then remove or update the higher-priority source |
| The file contains the new value, but Dodaios shows another value | A profile or `DODAIOS__...` override masks it | Read the precedence table and inspect the process's deployment configuration |
| A named profile appears to do nothing | The profile is `default`, the YAML file is missing, or it was placed beside `DODAIOS_CONFIG` instead of in the project `profiles/` directory | Check `DODAIOS_PROFILE`, the fixed profile path, and the YAML name |
| Dodaios rejects the configuration on start | An advanced TOML or YAML edit has invalid syntax or a typed value is invalid | Restore your known-good copy; generic Control API writes roll back automatically when their reload test fails |
| A desktop or audio setting persists but does nothing | The host lacks the required session, device, permission, or optional component | Check the operation's `available` or `supported` result and read [Platform Support](platform-support) |
| A removed credential still appears configured | It comes from an operator environment variable or another external login | Remove it from the original source, restart, and follow [Credentials and Secrets](credentials-and-secrets) |
| `[voice] mode` or `[voice] profile` from an older guide disappears from the file | Voice calls run only on realtime providers. Both keys are retired and removed at start; an old ChatGPT-plan voice moves to GPT-Live on the ChatGPT subscription | Pick the realtime provider under **Settings > API Keys > Live calls**; do not add the keys back |
| A current API setting is missing from CLI help | The dynamic OpenAPI cache describes an older server | Run `dodaios refresh`, reconnect to the intended server, then open `dodaios api --help` again |

## Next Steps

- Use [Settings and Appearance](settings-and-appearance) for step-by-step help
  with everyday desktop controls.
- Read [Providers and API Keys](providers-and-api-keys) before changing a
  provider, model, voice, or connection.
- Review [Credentials and Secrets](credentials-and-secrets) before adding,
  rotating, or removing private access.
- Open [Platform Support](platform-support) to check which settings can apply
  on Windows, macOS, Linux, and headless hosts.
