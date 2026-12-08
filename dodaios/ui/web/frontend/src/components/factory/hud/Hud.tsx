import { useState } from "react";
import { Construction, Eye, Footprints, LogOut, RadioTower, TramFront, UserRound, Volume2, VolumeX, X } from "lucide-react";

import { AgentMark } from "@/components/agentic/AgentMark";
import { cn } from "@/lib/utils";

import type { FactoryOrder } from "../data/orders";
import { WORKSHOP_IDS, type WorkshopId } from "../data/workshopRouter";
import type { Say } from "../line/plateArt";
import type { CameraMode } from "../world/cameraRig";
import type { HudState, Prompt } from "../world/engine";
import { hashUnit } from "../world/textures";

export interface HudProps {
  say: Say;
  hud: HudState | null;
  orders: FactoryOrder[];
  fixture: boolean;
  offline: boolean;
  asking: FactoryOrder | null;
  onHandheld: () => void;
  onAnswer: (sessionId: string) => void;
  onExit: () => void;
  onCameraMode?: (mode: CameraMode) => void;
  onFocusWorkshop?: (id: WorkshopId) => void;
  onToggleSound?: () => void;
  onToggleView?: () => void;
}

const LEVEL_KEY = ["hud.level.first", "hud.level.inspection", "hud.level.bench"] as const;

/** The person is always somebody in the works: on foot, or riding the tram. */
const CAMERA_MODES: readonly { id: CameraMode; icon: typeof Eye }[] = [
  { id: "walk", icon: Footprints },
  { id: "tram", icon: TramFront },
];

function promptText(prompt: Prompt, say: Say, orders: FactoryOrder[], hud: HudState): string {
  const order = prompt.sessionId ? orders.find((entry) => entry.session_id === prompt.sessionId) : undefined;
  switch (prompt.action) {
    case "alight": return say("prompt.alight", { n: (prompt.stop ?? 0) + 1 });
    case "alightNext": return say("prompt.alight_next", { n: (prompt.stop ?? 0) + 1 });
    case "rideOn": return say(hud.tram.down ? "prompt.ride_down" : "prompt.ride_up");
    case "board": return say("prompt.board");
    case "call": return say("prompt.call");
    case "open": return say("prompt.open", { code: order?.code ?? "" });
    case "talk": return say("prompt.talk", { agent: order?.agent_label ?? "" });
    default: return say("prompt.replay");
  }
}

export function Hud({
  say, hud, orders, fixture, offline, asking,
  onHandheld, onAnswer, onExit, onCameraMode, onFocusWorkshop, onToggleSound, onToggleView,
}: HudProps) {
  const [betaBannerOpen, setBetaBannerOpen] = useState(true);
  const here = hud?.sessionId ? orders.find((order) => order.session_id === hud.sessionId) ?? null : null;
  const waiting = orders.filter((order) => order.question !== null).length;
  const activeSet = new Set(hud?.activeWorkshops ?? []);

  let place = "";
  if (hud) {
    if (hud.aboard) {
      place = hud.tram.atStop !== null ? say("hud.tram_at", { n: hud.tram.atStop + 1 }) : say("hud.tram_to", { n: hud.tram.next + 1 });
    } else if (hud.activeWorkshop) {
      place = say(`workshops.${hud.activeWorkshop}`);
    } else if (hud.stop !== null) {
      place = `${say("stop.name", { n: hud.stop + 1 })} · ${say(LEVEL_KEY[hud.level])}`;
    }
  }

  return (
    <div className="factory-hud" data-testid="factory-hud">
      <div className="factory-hud-top">
        <button type="button" className="factory-button" data-testid="factory-exit" onClick={onExit}>
          <LogOut className="h-3.5 w-3.5" />{say("hud.exit")}
        </button>
        <div className="factory-place" data-testid="factory-place">
          <p className="flex items-center gap-2 text-[13px] font-semibold">
            <span className="truncate">{place || say("hud.title")}</span>
            <span className="factory-beta-badge" data-testid="factory-beta-badge">{say("hud.beta_badge")}</span>
          </p>
          {here && (
            <p className="flex items-center gap-1.5 text-[12px] opacity-80" style={{ ["--factory-hue" as string]: String(Math.round(hashUnit(here.session_id) * 360)) }}>
              <span className="factory-dot" aria-hidden />
              <AgentMark agent={here.agent} label={here.agent_label} variant="plain" size="sm" />
              <span className="truncate">#{here.code} · {here.title}</span>
            </p>
          )}
        </div>
        <span className="flex-1" />

        {hud && onCameraMode && (
          <div className="factory-cam-bar" role="group" aria-label={say("hud.title")} data-testid="factory-camera-bar">
            {CAMERA_MODES.map(({ id, icon: Icon }) => (
              <button
                key={id}
                type="button"
                data-testid={`factory-cam-${id}`}
                className={cn("factory-cam-btn", hud.cameraMode === id && "is-on")}
                onClick={() => onCameraMode(id)}
              >
                <Icon className="h-3.5 w-3.5" />
                <span>{say(`camera.${id}`)}</span>
              </button>
            ))}
            {onToggleView && hud.cameraMode === "walk" && (
              <button type="button" data-testid="factory-view-toggle" className="factory-cam-btn" onClick={onToggleView}>
                {hud.view === "third" ? <UserRound className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                <span>{say(hud.view === "third" ? "hud.view_third" : "hud.view_first")}</span>
                <kbd className="factory-key">V</kbd>
              </button>
            )}
          </div>
        )}

        {hud && onToggleSound && (
          <button
            type="button"
            className={cn("factory-button", hud.soundEnabled && "is-primary")}
            data-testid="factory-sound-toggle"
            aria-label={say(hud.soundEnabled ? "hud.sound_on" : "hud.sound_off")}
            onClick={onToggleSound}
          >
            {hud.soundEnabled ? <Volume2 className="h-3.5 w-3.5" /> : <VolumeX className="h-3.5 w-3.5" />}
          </button>
        )}

        {fixture && <span className="factory-chip" data-tone="ask" data-testid="factory-fixture-badge">{say("hud.fixture")}</span>}
        {offline && <span className="factory-chip" data-tone="bad">{say("hud.offline")}</span>}
      </div>

      {betaBannerOpen && (
        <div className="factory-beta-banner-wrap">
          <div className="factory-beta-banner" role="status" data-testid="factory-beta-banner">
            <div className="factory-beta-stripe" aria-hidden />
            <div className="factory-beta-banner-body">
              <div className="factory-beta-stamp" aria-hidden>
                <Construction className="h-5 w-5" />
                <span>{say("hud.beta_badge")}</span>
              </div>
              <div className="min-w-0 flex-1">
                <p className="factory-beta-title">{say("hud.beta_title")}</p>
                <p className="factory-beta-text">{say("hud.beta_body")}</p>
              </div>
              <button
                type="button"
                className="factory-button is-primary shrink-0"
                data-testid="factory-beta-dismiss"
                onClick={() => {
                  setBetaBannerOpen(false);
                  document.querySelector<HTMLElement>("[data-testid=factory-world]")?.focus({ preventScroll: true });
                }}
              >
                {say("hud.beta_dismiss")}
              </button>
              <button
                type="button"
                className="factory-icon-button shrink-0"
                aria-label={say("hud.beta_dismiss")}
                onClick={() => {
                  setBetaBannerOpen(false);
                  document.querySelector<HTMLElement>("[data-testid=factory-world]")?.focus({ preventScroll: true });
                }}
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        </div>
      )}

      {hud && onFocusWorkshop && (
        <nav className="factory-workshop-dock" aria-label={say("hud.workshops_nav")} data-testid="factory-workshop-dock">
          {WORKSHOP_IDS.map((id, idx) => {
            const num = String(idx + 1).padStart(2, "0");
            const active = activeSet.has(id);
            const focused = hud.activeWorkshop === id;
            return (
              <button
                key={id}
                type="button"
                data-testid={`factory-jump-${id}`}
                title={say(`workshops.${id}`)}
                className={cn("factory-ws-pill", focused && "is-focused", active && "is-active")}
                onClick={() => onFocusWorkshop(id)}
              >
                <span className="factory-ws-dot" aria-hidden />
                <span>{num}</span>
              </button>
            );
          })}
        </nav>
      )}

      <div className="factory-device-dock">
        <button type="button" className="factory-button is-device" data-testid="factory-handheld-button" onClick={onHandheld}>
          <RadioTower className="h-3.5 w-3.5" />{say("hud.handheld")}
          <kbd className="factory-key">Tab</kbd>
          {waiting > 0 && <span className="factory-tab-count" data-alert="1">{waiting}</span>}
        </button>
      </div>

      {hud?.looking && <span className="factory-crosshair" aria-hidden />}

      {asking?.question && (
        <button type="button" className="factory-toast" data-testid="factory-question-toast" onClick={() => onAnswer(asking.session_id)}>
          <AgentMark agent={asking.agent} label={asking.agent_label} variant="plain" size="sm" />
          <span className="min-w-0 flex-1 text-left">
            <span className="block text-[12px] font-semibold">{say("hud.asks", { agent: asking.agent_label, code: asking.code })}</span>
            <span className="block truncate text-[12px] opacity-80">{asking.question.prompts[0]?.text || asking.question.summary || say("handheld.plan_ready")}</span>
          </span>
          <kbd className="factory-key">Tab</kbd>
        </button>
      )}

      <div className="factory-hud-bottom">
        <div className="factory-prompts" data-testid="factory-prompts">
          {hud?.gettingOff && (
            <span className="factory-prompt" data-action="gettingOff" data-testid="factory-getting-off">
              {say("prompt.getting_off", { n: hud.tram.next + 1 })}
            </span>
          )}
          {(hud?.prompts ?? []).map((prompt) => (
            <span key={prompt.action} className="factory-prompt" data-action={prompt.action}>
              <kbd className="factory-key">{prompt.key}</kbd>{hud ? promptText(prompt, say, orders, hud) : ""}
            </span>
          ))}
        </div>
        <p className="factory-hint">
          {hud?.aboard ? say("hud.hint_aboard") : hud?.looking ? say("hud.hint_looking") : say("hud.hint")}
          {hud ? ` · ${say(`camera.${hud.cameraMode}`)}` : ""}
        </p>
      </div>
    </div>
  );
}
