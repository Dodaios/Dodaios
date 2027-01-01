# Threat model and privacy gates

Assets: voice templates and consent, owner/session credentials, private memory, desktop/phone controls, operation receipts. Trust boundaries: mic/TV, UI content, LLM, network, OS privileged service, local database and backup. STRIDE analysis:

| Threat | Control | AC |
|---|---|---|
| Spoofing via replay/TTS/short yes | voice hint only, unknown, independent auth/approval | 04–07,12 |
| Imitating a member's voice to read that member's memory (accepted by the owner) | reach limited to that member's rows inside the owner's session; never protected operations, secrets, settings or another principal (ADR 0006) | 06–07 |
| Imitating a member's voice to erase their voiceprint | erasure removes the voiceprint only, memory stays; re-enrollment restores; audit records the erase | 03 |
| Tampering with weights, command stream, node IDs | digest pin, strict parser, fresh generation, bounds, allowlist | 02,09–10,21 |
| Repudiation or duplicate action | per-op receipt, bounded redacted audit, uncertain on crash | 11,24 |
| Information disclosure via memory, screen, logs, backups | scope checks, no raw biometrics, AEAD, protected surfaces, tombstones | 03,06–07,14,22,24 |
| Denial of service via stream/CPU/pair guesses | deadline, queue/size limits, attempt limits, stop bypass | 02,09,13,15 |
| Phone audio sent for identification | compared on the desktop only, never stored as raw audio; no voiceprint on the phone; LAN-only pinned TLS | 04,19 |
| Elevation via shared key/PWA widening/Android permissions | separate scopes, per-device auth, local policy, no auto granting, revoke | 15–16,20–23 |

Biometric data is sensitive; obtain affirmative informed consent per speaker, explain purpose/local processing and deletion, never enroll bystander audio. Assess applicable privacy and distribution obligations before release (not legal advice). No biometric authentication or covert surveillance. Test negative cases with synthetic or explicitly consented disposable fixtures; never collect production data in CI. Security reviewer must verify all endpoints, credential rotation, CSRF/origin, IDOR, sensitive data redaction, backup restoration, and stop race before rollout. No permission bypass or unattended access to third-party apps.
