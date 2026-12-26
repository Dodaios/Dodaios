/**
 * A pane's heavy setup, one slice of the main thread at a time.
 *
 * Opening a grid builds every pane in the same React commit: a terminal
 * emulator and its DOM, a glyph measurement, a GPU context with its shaders,
 * a first fit and a socket. React runs all of those effects in ONE task, so a
 * fresh grid held the main thread for the sum of its builds — about 30 ms of
 * script per pane before any GPU work, and in headless Chromium a single
 * 1.3-1.9 s task for eight to sixteen panes (2026-12-15). No key, click or
 * frame got through until the last pane was done, and then every pane
 * appeared at once.
 *
 * The work does not shrink; the order does not change. What changes is that
 * the browser gets the thread back between builds: the first build of a slice
 * runs at once, and a build asked for after the slice's budget is spent waits
 * for a task of its own. Panes appear one after another within a few frames,
 * and input is answered in between.
 *
 * Deliberately module-global, like ./paneReflowQueue: every grid on the page
 * draws on the same single thread, so a queue per grid would let two grids
 * opening together stack their builds into one task again.
 *
 * Scheduled with `setImmediate` or a `MessageChannel`, never a timer or an
 * animation frame: a hidden window clamps timers to one a second and delivers
 * no frames at all, and a workspace opened by voice while the app sits behind
 * another window still has to build and connect its panes.
 */

/**
 * How long one slice may keep building before the rest wait for the next task.
 *
 * Under half a frame, so a slice that started mid-frame still leaves the
 * browser room to paint. A build that alone takes longer still runs whole —
 * one pane is the unit of work — but never shares its task with another.
 */
export const SETUP_SLICE_MS = 8;

interface Job {
  run: () => void;
}

/** Builds waiting for a slice, in the order they were asked for. */
const waiting: Job[] = [];
/** When the current slice began, or null between slices. */
let sliceStart: number | null = null;
let posted = false;

function now(): number {
  return typeof performance !== "undefined" ? performance.now() : Date.now();
}

let channel: MessageChannel | null = null;

function post(): void {
  if (posted) return;
  posted = true;
  // The same order React's own scheduler prefers: `setImmediate` where it
  // exists (Node, where an open MessageChannel would keep the process alive),
  // a MessageChannel in every browser, a timer only as the last resort.
  if (typeof setImmediate === "function") {
    setImmediate(drain);
    return;
  }
  if (typeof MessageChannel === "function") {
    if (channel === null) {
      channel = new MessageChannel();
      channel.port1.onmessage = drain;
    }
    channel.port2.postMessage(null);
    return;
  }
  setTimeout(drain, 0);
}

/** Start a slice if none is running; true while the running one has budget left. */
function sliceHasRoom(): boolean {
  if (sliceStart === null) {
    sliceStart = now();
    // The next task starts a fresh slice, whether or not anything waits.
    post();
    return true;
  }
  return now() - sliceStart < SETUP_SLICE_MS;
}

function runQueued(job: Job): void {
  try {
    job.run();
  } catch (error) {
    // Nothing above a queued build can catch it any more — React handed this
    // work over when the effect returned. Report it the way an uncaught error
    // would be, and keep building the panes behind it.
    if (typeof reportError === "function") reportError(error);
    else console.error(error);
  }
}

function drain(): void {
  posted = false;
  sliceStart = null;
  while (waiting.length > 0 && sliceHasRoom()) {
    runQueued(waiting.shift()!);
  }
  if (waiting.length > 0) post();
}

/**
 * Run `build` now if the current slice has room, or in a later task if not.
 *
 * `mayRunNow: false` always waits for a later task — for work that must see
 * the whole commit it was asked from, such as a pane taking a GPU context back
 * from a sibling that the same commit is about to park.
 *
 * Returns the cancel for a build that has not run yet — a pane unmounted, or
 * rebuilt for another reason, before its turn came. Cancelling a build that
 * already ran does nothing; undoing it is the caller's own teardown.
 */
export function schedulePaneSetup(build: () => void, mayRunNow = true): () => void {
  if (mayRunNow && waiting.length === 0 && sliceHasRoom()) {
    // Synchronous, exactly as an effect running it directly: an error here
    // still reaches the component that asked.
    build();
    return () => {};
  }
  const job: Job = { run: build };
  waiting.push(job);
  post();
  return () => {
    const at = waiting.indexOf(job);
    if (at >= 0) waiting.splice(at, 1);
  };
}

/** Test hook: how many builds are waiting for a slice. */
export function pendingPaneSetups(): number {
  return waiting.length;
}
