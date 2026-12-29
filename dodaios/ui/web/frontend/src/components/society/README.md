# components/society — Agent Society frontend

The parts of the former Agents section that the assistant's chat, the coding
threads and shared meetings still use. Named agents left the product on
2026-11-11 (`dodaios/society/README.md`), so the section itself cannot be opened.
Delegations, waiting messages and routine runs render as folded cards in the chat
(`chat/ChatActivity.tsx`).

Folders: `chat/`, `card/`, `companion/` and `browser/` draw the chat, the profile, the looks
and the browser of an agent; `figures/` and `world/` hold the 3D figures and what is left of
the island.

Binding frontend rules: every canvas mounts through `useWebglSurface` (AP-32 context-loss
recovery + context budget); rAF pauses via IntersectionObserver, never `document.hidden`; the whole
section is a lazy route chunk; light AND dark mode via theme tokens; one-viewer layout doctrine
(no page scroll, overflow into drawers); all strings through the hand-formatted locale files.
