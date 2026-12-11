// @vitest-environment jsdom
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { TacticalMinimap } from "./TacticalMinimap";
import { sectors, WORLD_ORIGIN_CM, WORLD_SIZE_CM } from "./plots";

const say = (key: string) => key;

describe("TacticalMinimap", () => {
  it("renders all 12 strategic sectors across the 16x16 km map and selects a sector on click", () => {
    const onSelectSector = vi.fn();
    const onJumpWorld = vi.fn();
    const onOverview = vi.fn();
    render(
      <TacticalMinimap
        activeDistrict="foundry"
        sites={[{ plotId: "foundry-0", stage: "active", workers: 2, pieces: [] }]}
        camera={{ x: -140000, y: -200000, z: 50000, yaw: 90, distance: 18000 }}
        onSelectSector={onSelectSector}
        onJumpWorld={onJumpWorld}
        onOverview={onOverview}
        say={say}
      />,
    );
    expect(sectors).toHaveLength(12);
    for (const sector of sectors) {
      expect(screen.getByTestId(`alpine-region-${sector.id}`)).toBeTruthy();
    }
    fireEvent.click(screen.getByTestId("alpine-region-shipyard"));
    expect(onSelectSector).toHaveBeenCalledWith("shipyard");
    expect(onJumpWorld).not.toHaveBeenCalled();
  });

  it("maps clicks on open terrain to 16x16 km Unreal world coordinates", () => {
    const onJumpWorld = vi.fn();
    const { container } = render(
      <TacticalMinimap
        activeDistrict="summit"
        sites={[]}
        camera={null}
        onSelectSector={vi.fn()}
        onJumpWorld={onJumpWorld}
        onOverview={vi.fn()}
        say={say}
      />,
    );
    const mapEl = container.querySelector(".alpine-minimap-map") as HTMLDivElement;
    mapEl.getBoundingClientRect = () => ({
      left: 0,
      top: 0,
      width: 200,
      height: 200,
      right: 200,
      bottom: 200,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    });
    fireEvent.click(mapEl, { clientX: 100, clientY: 100 });
    expect(onJumpWorld).toHaveBeenCalledWith(
      WORLD_ORIGIN_CM + 0.5 * WORLD_SIZE_CM,
      WORLD_ORIGIN_CM + 0.5 * WORLD_SIZE_CM,
    );
  });
});
