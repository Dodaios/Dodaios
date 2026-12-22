/** Low-resolution desktops for the rest of the studio. A desk near the camera
 * can also carry its live steps, with the person's source permission. */
import { memo, useMemo, useRef } from "react";
import { FolderPlus } from "lucide-react";
import { Sidebar } from "@/components/layout/Sidebar";
import { TopBar } from "@/components/layout/TopBar";
import { Surface } from "./adapter";
import type { DeskData, LiveDesk, WallData } from "./contract";
import { Current, useT } from "./i18n";
import { Thread } from "./thread/Thread";
import { Inspector } from "./Inspector";
import { MiniEditor } from "./MiniEditor";
import "./wall.css";

const IDLE = 38;
const STATES = new Set([
  "idle",
  "running",
  "waiting",
  "done",
  "cancelled",
  "stale",
  "error",
  "unknown",
]);
const ACTIVITIES = new Set([
  "thinking",
  "building",
  "writing",
  "reading",
  "searching",
  "testing",
  "delegating",
  "shell",
  "working",
]);
const LABELS = [...STATES, ...ACTIVITIES, "agent", "checks", "shared", "recent_activity"];
type PublicSeat = Pick<
  DeskData,
  | "seat"
  | "runner"
  | "label"
  | "running"
  | "state"
  | "activity"
  | "files"
  | "passed"
  | "failed"
  | "lang"
  | "words"
>;

function count(value: number | undefined) {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : 0;
}

// Only the runner's display name is public. Do not retain a callable handle,
// thread identity, filenames, file data, products, timestamps or a command.
function publicSeat(source: Partial<DeskData>, seat: number) {
  const state = source.state && STATES.has(source.state) ? source.state : "unknown";
  const running = source.running === true && state === "running";
  return {
    seat,
    label:
      typeof source.label === "string" && /^[\p{L}\p{N} _+.-]{1,48}$/u.test(source.label)
        ? source.label
        : "",
    runner:
      typeof source.runner === "string" && /^[\p{L}\p{N}_+.-]{1,48}$/u.test(source.runner)
        ? source.runner
        : "",
    running,
    state,
    activity: running && source.activity && ACTIVITIES.has(source.activity) ? source.activity : state,
    files: count(source.files),
    passed: count(source.passed),
    failed: count(source.failed),
  };
}

// The project's actual disconnected workspace state (ThreadView). There is
// no client, project picker or action behind this shared, unassigned slot.
function EmptyThread() {
  const t = useT();
  return (
    <div
      className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center"
      data-testid="thread-view-empty"
    >
      <FolderPlus className="h-8 w-8 text-muted-foreground/70" />
      <h1 className="text-lg font-medium">{t("ide_threads.connect_a_project")}</h1>
      <p className="max-w-md text-sm text-muted-foreground">{t("ide_threads.empty_body")}</p>
      <span className="mt-2 rounded-md border border-border px-3 py-1.5 text-sm">
        {t("ide_threads.connect_folder")}
      </span>
    </div>
  );
}

const PANELS = ["thread", "center", "tools"] as const;

// Only public, scalar properties enter the memoized cell. A new roster packet
// cannot repaint all 114 screens just because it has new object identities.
const Cell = memo(function Cell(seat: PublicSeat & { live?: LiveDesk }) {
  const inactive = seat.seat === IDLE;
  const data: DeskData = {
    ...seat,
    vacant: inactive,
    scope: 0,
    project: "",
    badge: "",
    partner: "",
    recent: [],
    shell: "",
    shellState: "idle",
  };
  return (
    <div
      data-wall-seat={seat.seat}
      style={{
        left: 2 + (seat.seat % 7) * 562,
        top: 2 + Math.floor(seat.seat / 7) * 166,
      }}
    >
      <Current.Provider value={data}>
        <div className="wall-screens">
          {PANELS.map((role) => (
            <Surface.Provider value={role} key={role}>
              <div
                data-cabinet={role}
                className="relative isolate flex h-full w-full overflow-hidden bg-background text-foreground"
              >
                {(role === "center" || (role === "thread" && !seat.live?.edit)) && (
                  <Sidebar width={260} />
                )}
                <main className="relative flex min-w-0 flex-1 flex-col">
                  <div className="h-8 shrink-0" data-testid="caption-rule" />
                  <div className="jarvis-sheet relative flex min-h-0 flex-1 flex-col">
                    <TopBar />
                    <div className="relative flex h-full min-h-0 min-w-0 flex-col bg-background text-foreground">
                      {role === "tools" ? (
                        <Inspector />
                      ) : inactive && role === "center" ? (
                        <EmptyThread />
                      ) : role === "center" && seat.live?.edit ? (
                        <MiniEditor live={seat.live} />
                      ) : (
                        <Thread data={data} />
                      )}
                    </div>
                  </div>
                </main>
              </div>
            </Surface.Provider>
          ))}
        </div>
      </Current.Provider>
    </div>
  );
});

export function Wall({ wall }: { wall: WallData }) {
  // Native packets carry a new dictionary instance. Intern only the display
  // vocabulary used by the public views and react to a real language change.
  const key = JSON.stringify(LABELS.map((k) => [k, wall.words[k] || ""]));
  const words = useMemo(() => Object.fromEntries(JSON.parse(key)), [key]);
  // Each packet is fresh JSON. Keep the object of an unchanged desk, so its
  // keys keep playing and no other screen repaints.
  const known = useRef(new Map<number, { text: string; live: LiveDesk }>());
  const liveSeat = (index: number, live?: LiveDesk) => {
    if (!live) {
      known.current.delete(index);
      return undefined;
    }
    const text = JSON.stringify(live);
    if (known.current.get(index)?.text !== text) known.current.set(index, { text, live });
    return known.current.get(index)!.live;
  };
  return (
    <div data-wall="" aria-hidden="true">
      {Array.from({ length: IDLE }, (_, index) => {
        const row = wall.seats[index];
        if (!row || row.seat !== index) return null;
        return (
          <Cell
            key={index}
            {...publicSeat(row, index)}
            live={liveSeat(index, row.live)}
            lang={wall.lang}
            words={words}
          />
        );
      })}
      <Cell key={IDLE} {...publicSeat({ state: "idle" }, IDLE)} lang={wall.lang} words={words} />
    </div>
  );
}
