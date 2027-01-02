# UX flows and screen inventory

## SCR-01 — trusted desktop enrollment

Settings > Phone shows the configured HTTPS origin, connection readiness and existing conversations. Current conversation is preselected; owner may select additional existing sessions. Show the fixed summary: notifications, question answers and one-time approvals; no new messages, microphone, settings or standing grants. Show expiry. Create a short-lived QR only when the HTTPS origin is usable; display expired/used/error states. No phone enrollment silently expands access.

## SCR-02 — phone decision inbox

After pairing show enrolled conversations and pending decision counts, notification state and last successful refresh. Cards show source conversation, question/action type and current status. Empty, loading, offline, expired, revoked and unsupported states are distinct. No general composer or microphone. Manual refresh and reconnect remain available. A missing push permission does not disable connected use.

## SCR-03 — question detail and review

Render the entire question card, all choices, required markers, single/multi selection, and text only where the schema allows it. Recommendations may be annotated but are never silently submitted. Preserve answered fields from authoritative state. Explicit review then Submit; focus errors and use accessible labels. A stale revision requires reload and review; never carry old choices automatically into a changed question.

## SCR-04 — exact-action approval

Show conversation, action, target, consequence and the full safe parameter preview. Separate Allow once and Deny once buttons; neither preselected. Approval is never available from notification buttons. Unsafe/truncated/changed previews and absent once-capabilities show desktop-required. Do not render markup or executable links from the action. Argument editing, plan approval, credential forms and standing rules are excluded.

## SCR-05 — delivery and device state

Submitting disables duplicate taps but server deduplication remains authoritative. Accepted means recorded, not completed. Unknown delivery shows Recheck and explicit Retry where safe; no offline queue. Resolved elsewhere, expired and desktop-required are terminal until a new revision is fetched. Local sign-out clears memory, but failed server revocation says remote access may remain active and points to desktop revoke. Settings never claims push or connection readiness without a check.

All screens use existing locale resolution and design tokens. Cover keyboard navigation, screen-reader live status without reading secrets aloud, 320px/390px viewports and >=44px controls. Static shell may be cached; decisions and drafts are not persisted to browser storage.
