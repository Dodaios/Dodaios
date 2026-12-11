import type { MouseEvent } from "react";
import type { Say } from "@/components/factory/line/plateArt";
import minimapRelief from "./minimapRelief.png";
import {
  sectors,
  sectorRoutes,
  WORLD_ORIGIN_CM,
  WORLD_SIZE_CM,
  type District,
  type Stage,
} from "./plots";
import type { CameraTelemetry } from "./UnrealWorld";
import type { WorldSite } from "./worldSite";

interface Props {
  activeDistrict: District;
  sites: WorldSite[];
  camera: CameraTelemetry | null;
  onSelectSector: (district: District) => void;
  onJumpWorld: (xCm: number, yCm: number) => void;
  onOverview: () => void;
  say: Say;
}

function toMapPct(cm: number): number {
  return Math.max(0, Math.min(100, ((cm - WORLD_ORIGIN_CM) / WORLD_SIZE_CM) * 100));
}

function sectorStage(district: District, sites: WorldSite[]): Stage | "vacant" {
  const matching = sites.filter(s => s.plotId.startsWith(`${district}-`));
  if (!matching.length) return "vacant";
  if (matching.some(s => s.stage === "active")) return "active";
  if (matching.some(s => s.stage === "review")) return "review";
  if (matching.some(s => s.stage === "complete")) return "complete";
  return "planned";
}

export function TacticalMinimap({
  activeDistrict,
  sites,
  camera,
  onSelectSector,
  onJumpWorld,
  onOverview,
  say,
}: Props) {
  const byId = new Map(sectors.map(s => [s.id, s]));

  const handleTerrainClick = (event: MouseEvent<HTMLDivElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const u = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
    const v = Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height));
    onJumpWorld(WORLD_ORIGIN_CM + u * WORLD_SIZE_CM, WORLD_ORIGIN_CM + v * WORLD_SIZE_CM);
  };

  return (
    <section className="alpine-minimap" aria-label={say("alpine.minimap")} data-testid="alpine-minimap">
      <header className="alpine-minimap-head">
        <span>{say("alpine.minimap")} · 16×16 km</span>
        <button type="button" onClick={onOverview} title={say("alpine.overview")}>
          {say("alpine.overview_short")}
        </button>
      </header>
      <div className="alpine-minimap-map" onClick={handleTerrainClick}>
        <img src={minimapRelief} alt="" className="alpine-minimap-bg" draggable={false} />
        <svg viewBox="0 0 100 100" className="alpine-minimap-svg" aria-hidden="true">
          <g className="alpine-minimap-grid">
            <line x1="25" y1="0" x2="25" y2="100" />
            <line x1="50" y1="0" x2="50" y2="100" />
            <line x1="75" y1="0" x2="75" y2="100" />
            <line x1="0" y1="25" x2="100" y2="25" />
            <line x1="0" y1="50" x2="100" y2="50" />
            <line x1="0" y1="75" x2="100" y2="75" />
          </g>
          <g className="alpine-minimap-routes">
            {sectorRoutes.map(([a, b]) => {
              const sa = byId.get(a);
              const sb = byId.get(b);
              if (!sa || !sb) return null;
              return (
                <line
                  key={`${a}-${b}`}
                  x1={toMapPct(sa.xCm)}
                  y1={toMapPct(sa.yCm)}
                  x2={toMapPct(sb.xCm)}
                  y2={toMapPct(sb.yCm)}
                />
              );
            })}
          </g>
          {camera && (
            <g
              className="alpine-minimap-cam"
              transform={`translate(${toMapPct(camera.x)} ${toMapPct(camera.y)}) rotate(${camera.yaw})`}
            >
              <polygon points="0,0 9,-4.5 9,4.5" />
              <circle cx="0" cy="0" r="1.9" />
            </g>
          )}
        </svg>
        {sectors.map(sector => {
          const state = sectorStage(sector.id, sites);
          const isCurrent = sector.id === activeDistrict;
          const label = say(`alpine.${sector.id}`);
          const leftPct = toMapPct(sector.xCm);
          const topPct = toMapPct(sector.yCm);
          const alignClass = `${leftPct < 24 ? " is-left" : leftPct > 76 ? " is-right" : ""}${topPct > 80 ? " is-bottom" : ""}`;
          return (
            <button
              key={sector.id}
              type="button"
              data-testid={`alpine-region-${sector.id}`}
              aria-current={isCurrent ? "location" : undefined}
              title={label}
              className={`alpine-sector-pin is-${state}${isCurrent ? " is-selected" : ""}${alignClass}`}
              style={{ left: `${leftPct}%`, top: `${topPct}%` }}
              onClick={event => {
                event.stopPropagation();
                onSelectSector(sector.id);
              }}
            >
              <span className="alpine-sector-dot" />
              <span className="alpine-sector-name">{label}</span>
            </button>
          );
        })}
      </div>
    </section>
  );
}
