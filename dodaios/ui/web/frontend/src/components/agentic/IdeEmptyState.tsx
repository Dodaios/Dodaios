import { FlaskConical, FolderPlus, Loader2 } from "lucide-react";
import { useT } from "@/i18n";
import { openPlayground } from "@/lib/gitApi";
import { useIdeProjectsStore } from "@/store/ideProjects";
import { useIdeThreadsStore } from "@/store/ideThreads";
import { prefillThreadDraft } from "./threads/threadDraftText";

export interface IdeEmptyStateProps {
  title: string;
  body: string;
  onConnect: () => void;
  onPlayground?: () => void;
  playgroundBusy?: boolean;
  testId?: string;
}

/** Open the playground project in thread mode with its starter prompt pre-filled (never auto-sent). */
export function openPlaygroundThread(projectId: string, starterPrompt: string): void {
  prefillThreadDraft(`draft:${projectId}`, starterPrompt);
  useIdeThreadsStore.getState().setLayout("threads");
  useIdeThreadsStore.getState().newThread(projectId);
}

/** One-click playground launch shared by the IDE empty states. */
export async function launchPlayground(
  connect: (path: string, name?: string, starterPrompt?: string) => Promise<void>,
  pushToast: (kind: "info" | "success" | "error", message: string) => void,
): Promise<void> {
  const store = useIdeProjectsStore.getState();
  if (store.playgroundBusy) return;
  store.setPlaygroundBusy(true);
  try {
    const result = await openPlayground();
    await connect(result.folder, result.name, result.starter_prompt);
  } catch (error) {
    pushToast("error", error instanceof Error ? error.message : String(error));
  } finally {
    useIdeProjectsStore.getState().setPlaygroundBusy(false);
  }
}

/**
 * Empty state shared between the IDE grid and thread surfaces.
 *
 * Offers both connecting an existing folder and launching the offline
 * Dodaios Playground repo (which pre-fills a starter prompt without sending).
 */
export function IdeEmptyState({
  title,
  body,
  onConnect,
  onPlayground,
  playgroundBusy,
  testId,
}: IdeEmptyStateProps) {
  const t = useT();
  const storeBusy = useIdeProjectsStore((state) => state.playgroundBusy);
  const busy = playgroundBusy ?? storeBusy;
  return (
    <div
      className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center"
      data-testid={testId}
    >
      <FolderPlus className="h-8 w-8 text-muted-foreground/70" aria-hidden="true" />
      <h1 className="text-lg font-medium">{title}</h1>
      <p className="max-w-md text-sm text-muted-foreground">{body}</p>
      <div className="mt-2 flex flex-wrap items-center justify-center gap-2">
        <button
          type="button"
          onClick={onConnect}
          disabled={busy}
          className="rounded-md border border-border px-3 py-1.5 text-sm hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
        >
          {t("ide_threads.connect_folder")}
        </button>
        {onPlayground && (
          <button
            type="button"
            data-testid="try-playground-btn"
            onClick={onPlayground}
            disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground hover:bg-primary/90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
          >
            {busy ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <FlaskConical className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {busy ? t("ide_threads.opening_playground") : t("ide_threads.try_playground")}
          </button>
        )}
      </div>
    </div>
  );
}

/** Loading or empty state for the IDE grid surface. */
export function IdeGridEmptyState({
  loading,
  hasProjects,
  onConnect,
  onPlayground,
}: {
  loading: boolean;
  hasProjects: boolean;
  onConnect: () => void;
  onPlayground: () => void;
}) {
  const t = useT();
  if (loading) {
    return (
      <div
        data-testid="agentic-ide-loading"
        className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground"
      >
        <Loader2 className="h-4 w-4 animate-spin" />
        {t("ide_view.loading_projects")}
      </div>
    );
  }
  return (
    <IdeEmptyState
      title={hasProjects ? t("ide_view.choose_workspace") : t("ide_threads.connect_a_project")}
      body={hasProjects ? t("ide_view.select_workspace_hint") : t("ide_view.connect_folder_hint")}
      onConnect={onConnect}
      onPlayground={onPlayground}
    />
  );
}
