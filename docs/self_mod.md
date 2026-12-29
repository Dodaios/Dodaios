# Self-Mod Pipeline — User Documentation (Phase 7)

Plan reference: [docsplansphase-7-self-mod/DODAIOS_SELFMOD_PLAN.md](../docsplansphase-7-self-mod/DODAIOS_SELFMOD_PLAN.md)
Bootstrap context: [docsplansphase-7-self-mod/PROJEKT_KONTEXT.md](../docsplansphase-7-self-mod/PROJEKT_KONTEXT.md)

## 1. What can I (the user) do, and what not?

Dodaios can, at runtime and on a voice or chat command, change its own
settings and create new skills. The same settings pipeline serves
`dodaios config set` and the Control API (`/api/control/config`). The Settings
pages of the app change settings too, through their own routes.

**Mutable settings:** which paths are allowed is fixed in code and derived from
the config schema (section 5). `dodaios config list` prints every path with its
risk tier and whether it needs a restart. The hand-reviewed ones
(`dodaios/core/self_mod/overrides.py`):

| Path | Risk tier | Restart? | What it does |
|---|---|---|---|
| `tts.provider` | ASK | no | TTS provider (e.g. from Grok Voice to Gemini Flash) |
| `tts.voice_de` | ASK | no | German TTS voice |
| `tts.voice_en` | ASK | no | English TTS voice |
| `tts.speed` | SAFE | no | Speaking speed |
| `tts.language_code` | ASK | yes | Text-to-speech output locale |
| `stt.provider` | ASK | yes | STT provider (speech-to-text) |
| `stt.language` | ASK | yes | Speech-to-text input locale hint |
| `brain.primary` | ASK | yes | Primary brain provider. Voice and chat cannot change it, only the CLI or the provider switch in the app |
| `brain.reply_language` | SAFE | no | Reply language (auto/de/en/es/pt/fr) |
| `brain.proactivity` | SAFE | no | Initiative (off/balanced/high) |
| `ui.theme` | SAFE | no | UI theme (dark/light/system) |
| `ui.language` | SAFE | no | Interface language (en/de/es/pt/zh) |
| `profile.language` | ASK | no | Profile language (legacy; `brain.reply_language` is canonical) |
| `computer_use.step_budget` | ASK | no | Computer-Use step ceiling per mission |

Every other allowed path is ASK and needs a restart.

**What Dodaios does NOT mutate:**
- API keys, tokens and passwords (only via the app's own key fields or the
  wizard, never by voice or chat)
- `security.*`, `safety.*`, `mcp_server.*`, `harness.*` and the other privileged
  paths in `dodaios/core/self_mod/forbidden.py`

## 2. What it sounds like (example conversation)

```
User:    "Wechsle TTS auf Gemini Flash."
Dodaios:  "Erledigt — TTS-Provider ist jetzt gemini-flash-tts."
```

The tool that changes a setting (`set_config_value`) has the tier `ask`, so the
permission mode decides whether a card comes first: a chat in Ask shows one, Bypass
(the default for voice) does not. Once the call runs, the change is written at once,
whatever the risk tier of the setting; there is no second "Bestätigen?" question <!-- i18n-allow -->
(`auto_apply="all"` in `dodaios/brain/factory.py`). The sentence after the change
is rendered from the real result (`dodaios/voice/config_readback.py`), so a
refused or rolled-back change is never announced as done. If a restart is needed,
the sentence says so.

The **new value comes last** on purpose: an STT mishear ("Karen" instead of
"Charon") stands out at the end of the sentence, and the user can say the change
again.

## 3. Audit trail

Every mutation — success, refusal (without the value), reject, veto, timeout,
pre-validate fail, rollback — is stored in `data/self_mod.log` as JSON Lines. Plan §AD-6:
no rotate, no truncate, append-only. Format:

```json
{
  "ts": "2026-04-26T11:42:08.123Z",
  "audit_id": "uuid4",
  "source": "voice|chat|ui",
  "requested_by": "hauptjarvis|sub-jarvis|user",
  "path": "tts.provider",
  "old_value": "elevenlabs",
  "new_value": "gemini-flash-tts",
  "ok": true,
  "rolled_back": false,
  "error": null
}
```

Values for sensitive paths (e.g. `*_api_key`, `*_token`) are masked with
`*` of the same length before being written (Plan §AP-2 defense-in-depth).

The app has no page for the audit log any more: the SelfModView page could
not be reached from any navigation and has been removed.

## 4. Rollback behavior

Before every mutation the `AtomicConfigWriter` creates a backup under
`DODAIOS_DATA_DIR/backups/self_mod/`, or under the platform user-data directory
when `DODAIOS_DATA_DIR` is not set. This keeps backup writes outside the config
watchdog scope. Backups from older installations remain discoverable and
restorable from `<jarvis.toml.parent>/.backups/`, but new backups are never
written there. If, after the write, the reload test
(`ConfigLoader.load()` on the config file) crashes — e.g.
because a subtle schema error slipped through pre-validate — the backup is
restored **automatically** and a `ReloadError` is raised. The user hears
"Konnte ich nicht speichern, ich habe den vorherigen Stand <!-- i18n-allow -->
wiederhergestellt." (I couldn't save it, I restored the previous state.) and
the audit has `rolled_back=true`.

**Manual restore:** the app has no page for it. `GET /api/self-mod/backups` lists
the backups and `POST /api/self-mod/restore` with the backup's `filename` and the
`admin_password` restores one. The password must be set first
(`python -m dodaios.core.admin_password` prints the hash for
`security.admin_password_hash`).

**Backup GC:** automatic after every mutation. Keeps at least 10 (floor),
at most 50 (FIFO cap). Backups older than 30 days are checked, but not
removed below the floor.

## 5. The mutable set — schema-derived (Voice-First Config Control, Wave 1.1)

The mutable set is **no longer a hand-maintained list**. It is computed once
(lazily, then cached) by walking the `JarvisConfig` schema: every leaf primitive
field (str/int/float/bool, incl. `Optional`/`Literal`) becomes voice-mutable,
minus `FORBIDDEN_PATTERNS`. See `dodaios/core/self_mod/schema_introspect.py`
(`introspect_mutable_specs`) and the curated `overrides.OVERRIDES` table.

**AD-1 / AP-11 are preserved (reinterpreted):** the set is still fixed by *code*
(the schema + overrides) and is computed at first use, NOT a runtime
`register()` the model could call. A new mutable field appears only by editing
`JarvisConfig` (which is code-reviewed). We only moved from "explicit list" to
"whole schema minus the deny layer". The model still cannot widen the set.

Adding/refining a setting:

1. A new leaf field on a `JarvisConfig` section is mutable **automatically** —
   no registry edit needed.
2. To refine it (a SAFE risk-tier so REST/CLI auto-applies it, a hot-reload
   `needs_restart=False`, a nicer spoken `description`), add a `SpecOverride`
   for its path in `dodaios/core/self_mod/overrides.py`.
3. For an **undeclared** `extra="allow"` key the schema walk can't see, the
   override must carry `pydantic_model_name` + `field_name` to force-include it
   (`ui.theme` still has both, although it is a declared field now).
4. The parity guard (`tests/unit/self_mod/test_registry.py::TestAllowlistField
   Parity`) checks every emitted spec against the real schema automatically.

**Forbidden paths** (`dodaios/core/self_mod/forbidden.py`): secrets / API keys /
privileged sections (`security.*`, `safety.*`, `harness.*`, `mcp_server.*`,
`*_api_key`, …) are NEVER in the set — read or write. They surface as an honest
voice *refusal*, not a confirmation. The "self-lockout" class is mostly closed
by architecture (no STT/TTS enable flags exist; the provider `enabled` list is a
`list`, which the walk skips; a broken config is rolled back) — see the module
docstring before adding any path there.

**Voice vs. REST/CLI confirmation:** the brain (voice/chat) wiring uses
`auto_apply="all"` (apply immediately, then an honest deterministic readback —
`dodaios/voice/config_readback.py`); REST/CLI keep the SAFE-auto / ASK-confirm
split (`auto_apply="safe_only"`).

## 6. Skill authoring

A voice or chat request like "Create a skill that pauses the music when I
speak" reaches the router tool `create-skill`
(`dodaios/plugins/tool/create_skill.py`). It makes one bounded call, never a
worker spawn: `SkillCreatorService.author`
(`dodaios/skills/creator_service.py`) builds the authoring context (attached
tools and installed skills), asks the brain ladder (active provider, then the
Tool Model, quality and frontier tiers) for a complete SKILL.md, and commits it
through the shared skill writer with `state: draft` forced (AP-15). When no
model can write the draft, the tool fails honestly and nothing lands on disk.
The Skills view's creator dialog uses the same service over
`POST /api/skills/creator/{draft,refine,validate,commit,author}`.

The draft lands in the user skills directory and is visible in the hot-reload
pool, but is **not active**.

Manual activation:
- Web UI: the Skills view shows the draft; enabling it
  (`POST /api/skills/{name}/enable`) promotes a healthy draft.
- CLI: `python -m dodaios.skills.cli --promote <slug>`.

The pre-promote lint blocks `eval/exec/os.system/subprocess(shell=True)`
as well as reflective bypasses (`getattr(__builtins__, "eval")`). Skills
that violate the allowlist fail at promote time (Plan §AP-11). It is a check
of the text, no sandbox: it finds these calls under their names and common
aliases, not behind every reflection, and does not read a block in another
language. What a skill may do is decided when its tools are called.

## 7. Invariants (AP-SM1..14)

Code changes in `dodaios/core/self_mod/`, the config writer and the
skill-authoring path must keep these:

- **Enforced in code, not in the prompt** (AP-SM1). The mutable set is decided
  in Python; it can never be widened by editing the config file (AP-SM11), and
  never includes `security.*`, `auth.*`, keyring entries or API keys (AP-SM9).
- **Secrets never travel by voice or chat** (AP-SM2).
- **Write pipeline order:** check the path, read, apply, validate the whole
  config with Pydantic before writing (AP-SM3), back up (AP-SM4), temp file +
  `os.replace`, reload synchronously with `ConfigLoader.load()` (AP-SM14),
  restore the backup and audit `rolled_back=true` if the reload fails, never
  swallow that failure (AP-SM5).
- **Backups live outside the watched config directory** (AP-SM13), or the
  hot reload loops.
- **Discrete tools** (`list_mutable_settings`, `get_config_value`,
  `set_config_value`, `create-skill`), no universal setter (AP-SM8).
  Skill authoring writes only through the skill registry's writer, and only
  drafts (AP-SM7).
- **Yes/no confirmation is a deterministic pattern match**, not an LLM call
  (AP-SM12).
- **Generated skills stay drafts**: the writer forces `state=draft` even if the
  frontmatter says otherwise, the trigger matcher skips drafts (AP-SM6), and
  drafts are written to the user skills directory, never to
  `dodaios/skills/builtin/` (AP-SM10). The one exception is a skill the
  self-build service made and proved by replay: it is promoted through the
  registry's own `promote` and goes live on trial
  ([ADR-0043](adr/0043-self-built-skills-go-live-on-trial.md)).
