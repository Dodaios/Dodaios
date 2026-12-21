# Engineering briefs

## Baseline and implementation plan

Reviewed at `7d3ddc8a2`. The chat and pane paths are distinct. See
[the input trace](engineering-intake.md) and [runtime delivery](engineering-delivery.md).
The five existing German fixtures exercise draft checks. They do not measure
the work order that reaches the coding thread.

| Step | Evidence at baseline | Acceptance condition, in dependency order |
|---|---|---|
| 1. Preserve intent | `briefs/assemble.quote_of` skips long utterances and synthesized orders. `prompt_blueprint.render_fallback` silently slices at 2,200 characters. | Direct requests survive byte for byte after existing chat normalization. A pane either delivers a complete order or reports its limit. |
| 2. Bound discovery | `briefs/synthesizer._seed_context` reads checks and glossary. The tool loop has a round limit but no total character limit. `RepoReader` can read sensitive files. | Constrain paths, reads, tool calls and context before exposing observations. No project execution, secrets, unrelated history or remote-to-local path confusion. |
| 3. Add engineering judgment | `prompt_blueprint._SHARED_RULES` asks for outcomes alone. `briefs/kit.Kit.as_dict` drops lenses and gaps. `field_terms.read` found no field for the professional video editor and inferred sprite sorting for a first-person shooter. | Keep useful specialist advice conditional, tie it to the request and a falsifiable observation. Skip trivial edits. Preserve unsupported or conflicting cases as uncertainties. |
| 4. Integrate | `handoff.synthesize` has no production caller. `SendMixin._send_prepare` forwards attachments, tool selections and screen context without translation. Lead, voice and society use a shared tool description. | One brief per eligible turn. No new provider selection on a coding seat, extra translation of a delegation or interference with commands, permissions, history, tools or cards. |
| 5. Verify | `briefs/acceptance.py` examines delegated work only. A successful turn alone cannot prove product behavior. | Compare original, frozen baseline and new deliveries. Check app events and runner input, execute independent outcome tests and report regressions, overhead and evidence boundaries. |

The change extends the existing writer, gate and delivery mechanisms. It keeps
language translation and general dictation formatting independent of coding.
