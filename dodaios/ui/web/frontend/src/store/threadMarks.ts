/**
 * The person's marks on coding threads as the backend keeps them: pinned,
 * archived, flagged, and a project's hand order. `ideThreads.ts` and
 * `threadFlags.ts` hold what is on screen and hand every change over here;
 * what an agent or another window changed comes back through the same door.
 *
 * It imports nothing up front: the event store reaches `ideThreads.ts`, which
 * registers itself here while it loads, so this has to be complete by then.
 */
export interface ThreadMarks {
  /** Thread ids with when they were pinned or archived. */
  pinned: Record<string, number>;
  archived: Record<string, number>;
  flags: Record<string, string>;
  /** Projects ordered by hand; a thread written to after `ordered_ms` stands above. */
  order: Record<string, { session_ids: string[]; ordered_ms: number }>;
}

/** Set once this browser profile handed its own marks over; before that the backend cannot know them. */
const ADOPTED_KEY = "jarvis.agenticIde.threadMarksAdopted.v1";

const holders: { apply: (marks: ThreadMarks) => void; own: () => Partial<ThreadMarks> }[] = [];

/** Register a store that shows marks: `apply` takes the backend's, `own` gives what the store holds. */
export function onThreadMarks(apply: (marks: ThreadMarks) => void, own: () => Partial<ThreadMarks>): void {
  holders.push({ apply, own });
}

// A read that left before a write may answer after it and would undo it on screen.
let version = 0;
let writing = 0;
let shown = "";
// Changes are stored in the order they were made.
let queue: Promise<unknown> = Promise.resolve();

async function send(path: string, method: string, body?: unknown): Promise<ThreadMarks | null> {
  const response = await fetch(`/api/agent-chat/${path}`, body === undefined ? { method } : {
    method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  // A backend from before the marks moved there: this profile keeps its own, as it did.
  if (response.status === 404 || response.status === 405) return null;
  const answer = (await response.json().catch(() => null)) as (Partial<ThreadMarks> & { detail?: unknown }) | null;
  if (!response.ok) throw new Error(typeof answer?.detail === "string" ? answer.detail : `HTTP ${response.status}`);
  if (!answer?.pinned || !answer.archived || !answer.flags || !answer.order) throw new Error("The answer holds no marks");
  return answer as ThreadMarks;
}

function adopted(): boolean {
  try { return localStorage.getItem(ADOPTED_KEY) !== null; }
  catch { return true; /* storage blocked: there is nothing of its own to hand over */ }
}

function show(marks: ThreadMarks | null, mine: number): void {
  if (!marks || mine !== version || writing > 0) return;
  const text = JSON.stringify(marks);
  if (text === shown) return;
  shown = text;
  for (const holder of holders) holder.apply(marks);
}

/** Hand over what this profile kept itself; null when the backend is too old to take it. */
async function handOver(): Promise<ThreadMarks | null> {
  // Both stores have to be here to say what they hold; a window without the sidebar loads only one.
  await Promise.all([import("@/store/ideThreads"), import("@/store/threadFlags")]);
  const own = Object.assign({}, ...holders.map((holder) => holder.own())) as Partial<ThreadMarks>;
  const marks = await send("thread-marks/adopt", "POST", own);
  if (marks) localStorage.setItem(ADOPTED_KEY, "1");
  return marks;
}

/** Read the marks; the first time, hand over this profile's own. */
export async function readThreadMarks(): Promise<void> {
  const mine = version;
  try {
    show(adopted() ? await send("thread-marks", "GET") : await handOver(), mine);
  } catch (error) {
    // The last known marks stay; the next notice or poll reads again.
    console.warn("Thread marks refresh failed:", error);
  }
}

function save(path: string, method: string, body: unknown): void {
  version += 1;
  writing += 1;
  shown = "";
  queue = queue
    // A thread the backend already knows is not taken over any more, so its older marks go first.
    .then(() => adopted() ? null : handOver())
    .then(() => send(path, method, body))
    .catch(async (error: unknown) => {
      const { useEventStore } = await import("@/store/events");
      useEventStore.getState().pushToast("error", error instanceof Error ? error.message : String(error));
    })
    .finally(() => {
      writing -= 1;
      version += 1;
      // Also takes a refused change back.
      if (writing === 0) return readThreadMarks();
    });
}

export function saveThreadMarks(sessionId: string, marks: { pinned?: boolean; archived?: boolean; flag?: string }): void {
  save(`sessions/${encodeURIComponent(sessionId)}/marks`, "PATCH", marks);
}

/** An empty list sorts the project by activity again. */
export function saveThreadOrder(projectId: string, sessionIds: string[]): void {
  save("thread-order", "PUT", { project_id: projectId, session_ids: sessionIds });
}
