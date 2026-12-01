/** Opening a model picker reads the catalog again once it is this old. */
const FRESH_MS = 60_000;
/** A CLI's model list can take over a minute (`agy models`): ask every 5 s for two minutes. */
const RETRY_MS = 5_000;
const RETRIES = 24;

/**
 * When one chat store reads its catalog again: while a coding CLI is still
 * listing its models, and when a picker is opened on an old copy. New models
 * then show up by themselves, without a restart.
 */
export function catalogRereads(load: () => void) {
  let loadedAt = 0;
  let retries = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;

  function stop(): void {
    if (timer !== null) clearTimeout(timer);
    timer = null;
  }

  return {
    /** A catalog arrived; `stillLoading` = a CLI has not answered yet. */
    loaded(stillLoading: boolean): void {
      stop();
      loadedAt = Date.now();
      if (!stillLoading) retries = 0;
      else if (retries < RETRIES) {
        retries += 1;
        timer = setTimeout(load, RETRY_MS);
      }
    },
    refresh(): void {
      if (Date.now() - loadedAt < FRESH_MS) return;
      retries = 0;
      load();
    },
    stop,
  };
}
