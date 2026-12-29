# components/society — Agent Society frontend

The parts of the former Agents section that the assistant's chat and the coding
threads still use. Named agents left the product on
2026-11-11 (`dodaios/society/README.md`), and the section itself is gone.
Delegations, waiting messages and routine runs render as folded cards in the chat
(`chat/ChatActivity.tsx`).

Folders: `chat/`, `card/`, `companion/` and `browser/` draw the chat, the profile, the looks
and the browser of an agent; `figures/` holds the recipe of a saved look, `create/` the
"New agent" dialog and `attention/` the list of what waits for the person.

Binding frontend rules: every canvas mounts through `useWebglSurface` (AP-32 context-loss
recovery + context budget); rAF pauses via IntersectionObserver, never `document.hidden`; light AND dark mode via theme tokens; one-viewer layout doctrine
(no page scroll, overflow into drawers); all strings through the hand-formatted locale files.
