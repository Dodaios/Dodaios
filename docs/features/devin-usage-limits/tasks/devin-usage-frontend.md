# Task: Exhausted quota display in frontend

- Update `headlineWindow` in `subscriptionsModel.ts` to promote exhausted (`>= 100%`) unscoped windows ahead of non-exhausted weekly windows.
- Render localized `ide_side_panel.subscriptions.exhausted` and `data-exhausted="true"` in `SubscriptionsTab.tsx` and `ThreadPlanUsage.tsx`.
- Add translations across all 5 locale files and unit tests in `ThreadPlanUsage.test.tsx`.
