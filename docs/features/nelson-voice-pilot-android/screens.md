# Screen manifest

Use existing desktop components, locale catalogs and accessibility patterns; native Compose uses semantic labels, screen-reader support, scalable text and non-color-only states. No pixel design approval or screenshots claimed. UI tasks must validate interaction, error and empty states.

| ID | Screen | States | Reuse and constraints |
|---|---|---|---|
| SCR-01 | Desktop Settings: Voice Profiles | Off; setup; consent; sample progress; poor quality; model unavailable; enrolled; revoke/delete pending and completed | Owner authentication, explicit consent, stop, delete; no raw score or audio shown |
| SCR-02 | Voice conversation identity indicator | Unknown; matched; ambiguous; unavailable; switched | Neutral status without private name on shared surface; no identity claim from voice alone |
| SCR-03 | Desktop Pilot mode | Disabled; unsupported; ready; observing; executing; verified; uncertain | Existing POAV indicator and mode controls; no separate driver |
| SCR-04 | Desktop approval and stop | Awaiting exact approval; denied; expired; stale; cancelled | Existing approval card; always-visible stop, Esc, human takeover |
| SCR-05 | Android pairing and device settings | Unpaired; scanning; scope review with cloud-routing disclosure; expired; connected; revoked; offline; list of paired phones | Native QR input, exact scopes, expiry, revoke each phone independently; existing PWA unaffected |
| SCR-06 | Android assistant and native actions | Idle; permission rationale; listening; thinking; executing; error; offline | Press-to-talk, visible capture, stop, local capability labels and verified result |
| SCR-07 | Android Pilot controls | Off; accessibility rationale; OS settings; ready; observing; confirmation; blocked; stopped | Foreground persistent session banner, exact local approval, system disable guidance |
| SCR-08 | Diagnostics and recovery | Empty; loading; verified; denied; uncertain; revoked; deletion pending | Redacted status/trace only, no replay button for uncertain actions |
| SCR-09 | Desktop memory view: speaker filter | Owner only; all; mine; per member; empty; delete pending and done | Existing memory view and delete controls; member rows listed by profile label; reachable only in the authenticated session, never by voice |

## Wireframes (conceptual)

Desktop: Settings > Voice profiles > [Enable] [Enroll] [Revoke]; profile list and consent prompt. Active Pilot: existing control border plus [Stop], exact proposed action and approval card. Android: [Pair] -> scope review -> [Connect]; assistant home [Talk] [Type] [Stop]; Pilot screen [Enable accessibility] [Start] with foreground banner and local confirmation. No background recording or automation. Every screen supports keyboard/TalkBack where applicable and explains blocked/unavailable actions.
