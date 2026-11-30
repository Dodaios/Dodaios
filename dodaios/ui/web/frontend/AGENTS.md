# Frontend rules

- **A canvas that zooms itself carries `data-own-wheel-zoom`** (#1929, #1941). The app zooms
  on Ctrl + wheel and on a wheel press then turn, from a capture listener on the window
  (`src/lib/appZoomWheel.ts`). Without the attribute the app steps its own zoom over a
  whiteboard, run graph, team canvas or timeline instead of the canvas zooming.
- **Draw into a portal target only once it is in the page.** `HomeView` lends the assistant's
  conversation to the node window through a detached element. Drawn before the element was
  placed, it had no height, the move to the last message went nowhere and every restart opened
  at the first message (#1795). Keep the `placed` flag (`views/HomeView.tsx`) for such targets.
- **No "Done: ... / Undo" toast after an assistant action** (#1831). The undo ledger and
  its route stay; the pop-ups (`undoToast.ts`) were removed on purpose, and four actions
  meant four stacked toasts. Do not bring one back.
