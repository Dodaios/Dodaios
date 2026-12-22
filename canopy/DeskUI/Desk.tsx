import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { TopBar } from "@/components/layout/TopBar";
import { Sidebar } from "@/components/layout/Sidebar";
import { Surface } from "./adapter";
import { Current } from "./i18n";
import type { DeskData, WallData } from "./contract";
import { Wall } from "./Wall";
import { Editor } from "./editor/Editor";
import { Inspector } from "./Inspector";
import { Pointer } from "./Pointer";
import { setClock } from "./playback";
import { Thread } from "./thread/Thread";
import "@/index.css";
import "./desk.css";

type WindowRole = "thread" | "center" | "tools";

function AppWindow({ role, data }: { role: WindowRole; data: DeskData }) {
  const center = role === "center";
  return (
    <Surface.Provider value={role}>
      <div
        data-cabinet={role}
        className="relative isolate flex h-full w-full overflow-hidden bg-background text-foreground"
      >
        {(center || (role === "thread" && !data.live?.edit)) && <Sidebar width={260} />}
        <main className="relative flex min-w-0 flex-1 flex-col">
          <div className="h-8 shrink-0" data-testid="caption-rule" />
          <div className="jarvis-sheet relative flex min-h-0 flex-1 flex-col">
            <TopBar />
            <div className="relative flex h-full min-h-0 min-w-0 flex-col bg-background text-foreground">
              {role === "tools" ? (
                <Inspector />
              ) : center && data.live?.edit ? (
                <Editor data={data} />
              ) : (
                <Thread data={data} />
              )}
            </div>
          </div>
        </main>
      </div>
    </Surface.Provider>
  );
}

const root = createRoot(document.getElementById("desk")!);
const pulse = document.getElementById("canopy-pulse")!;
// The native Dev caption reads this DOM property during render. Pass only
// the same public identifiers as the projected thread and project tree.
const caption = document.createElement("meta");
caption.id = "preview-identity";
function setCaption(data: DeskData | null) {
  // Keep the seat identifiable on a narrow monitor even with a long project name.
  const text = data ? [data.badge, data.label || data.project].filter(Boolean).join(" · ") : "";
  caption.content = text;
  if (!text) caption.remove();
  else if (!caption.isConnected) document.head.append(caption);
}
let generation = 0;
let slot = "";
let lease = 0;
function refresh(value: number) {
  pulse.style.backgroundColor = value & 1 ? "#1c2024" : "#121619";
}

window.canopyClock = setClock;

// Called only by the local engine, with a data envelope. A new owner never
// inherits an editor model, undo stack, focus, selection or pending frame.
window.canopyProject = (epoch: number, payload: string) => {
  if (!Number.isSafeInteger(epoch) || epoch <= generation) return;
  generation = epoch;
  try {
    if (typeof payload !== "string" || payload.length > 200000)
      throw new Error("Invalid workstation envelope");
    const text = new TextDecoder("utf-8", { fatal: true }).decode(
      Uint8Array.from(atob(payload), (c) => c.charCodeAt(0)),
    );
    const data: DeskData | WallData | null = JSON.parse(text);
    const wall = data && "wall" in data ? data : null;
    const projection = data && !("wall" in data) ? data : null;
    const identity = wall
      ? "public"
      : projection
        ? String(projection.seat) + "/" + projection.scope
        : "";
    if (identity !== slot) {
      ++lease;
      slot = identity;
    }
    document.documentElement.lang = data?.lang || "en";
    setCaption(projection);
    flushSync(() => {
      root.render(
        wall ? (
          <Wall wall={wall} />
        ) : projection ? (
          <Current.Provider key={lease} value={projection}>
            <AppWindow data={projection} role="thread" />
            <AppWindow data={projection} role="center" />
            <AppWindow data={projection} role="tools" />
            {projection.live && <Pointer live={projection.live} />}
          </Current.Provider>
        ) : null,
      );
    });
    const once = (next: () => void) =>
      requestAnimationFrame(() => {
        if (generation === epoch) next();
      });
    void document.fonts.ready.then(() =>
      once(() =>
        once(() => {
          if (generation !== epoch) return;
          document.title = "canopy:" + String(epoch);
          once(() =>
            once(() => {
              refresh(epoch);
              once(() => once(() => refresh(epoch + 1)));
            }),
          );
        }),
      ),
    );
  } catch {
    // Invalid bytes never reach a log or an error surface inside the scene.
    setCaption(null);
    flushSync(() => root.render(null));
    document.title = "canopy-error";
  }
};
