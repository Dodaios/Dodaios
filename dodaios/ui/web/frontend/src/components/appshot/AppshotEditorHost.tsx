import { Suspense, lazy } from "react";

import { useAppshotEditor } from "@/store/appshotEditor";

// The Radix Dialog shell, editor, and its strings load only when someone edits an appshot.
const AppshotEditorDialog = lazy(() =>
  import("./AppshotEditorDialog").then((m) => ({ default: m.AppshotEditorDialog })),
);

/**
 * The one place the appshot editor lives: a full-window dialog over whatever
 * view is open, so a click on the appshot card opens it without navigating
 * anywhere.
 *
 * Renders nothing while closed so neither `@radix-ui/react-dialog` nor the
 * editor bundle enters the startup chunk.
 */
export function AppshotEditorHost() {
  const openId = useAppshotEditor((s) => s.openId);
  const close = useAppshotEditor((s) => s.close);
  const applied = useAppshotEditor((s) => s.applied);

  if (openId === null) return null;

  return (
    <Suspense fallback={<div className="fixed inset-0 z-[95] bg-background" />}>
      <AppshotEditorDialog openId={openId} close={close} applied={applied} />
    </Suspense>
  );
}
