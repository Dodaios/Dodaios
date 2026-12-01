import { lazy, Suspense } from "react";
import { ViewErrorBoundary } from "@/components/ViewErrorBoundary";
import { useT } from "@/i18n";
import { useEventStore } from "@/store/events";

const ThreadTree = lazy(() => import("./threads/ThreadTree").then((module) => ({ default: module.ThreadTree })));

/** The sidebar's list; its code is fetched after the shell has painted. */
export function LazyIdeProjectTree() {
  const t = useT();
  const setActive = useEventStore((state) => state.setActiveSection);
  return <ViewErrorBoundary viewName={t("nav.agentic_ide")} resetKey="ide-project-tree" onRecover={() => setActive("chats")}>
    <Suspense fallback={<p role="status" aria-busy="true" className="px-3 py-4 text-sm text-muted-foreground">{t("common.loading")}</p>}>
      <ThreadTree />
    </Suspense>
  </ViewErrorBoundary>;
}
