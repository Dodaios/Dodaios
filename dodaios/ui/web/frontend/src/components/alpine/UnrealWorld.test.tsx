import { act, cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { UnrealWorld } from "./UnrealWorld";
import type { WorldSite } from "./worldSite";
import { framePoint, listenForFramePick } from "./streamPick";

const fake = vi.hoisted(() => ({
  send: vi.fn(),
  events: new Map<string, () => void>(),
  response: undefined as ((message: string) => void) | undefined,
}));
vi.mock("@epicgames-ps/lib-pixelstreamingfrontend-ue5.7", () => ({
  Config: class {},
  PixelStreaming: class {
    constructor(_: unknown, init: { videoElementParent: HTMLElement }) {
      init.videoElementParent.append(document.createElement("video"));
    }
    addEventListener(name: string, callback: () => void) { fake.events.set(name, callback); }
    addResponseEventListener(_: string, callback: (message: string) => void) { fake.response = callback; }
    removeResponseEventListener() { fake.response = undefined; }
    emitUIInteraction = fake.send;
    connect() { fake.events.get("dataChannelOpen")?.(); }
    disconnect() { fake.events.clear(); }
  },
}));

afterEach(() => {
  cleanup();
  fake.send.mockClear();
});

function size(video: HTMLVideoElement, width: number, height: number) {
  Object.defineProperties(video, {
    videoWidth: { configurable: true, value: width },
    videoHeight: { configurable: true, value: height },
    getBoundingClientRect: { configurable: true, value: () => ({ left: 10, top: 20, width: 200, height: 200 }) },
  });
}

function pointer(el: HTMLElement, type: string, x: number, y: number, primary = true) {
  const event = new MouseEvent(type, { bubbles: true, clientX: x, clientY: y, button: 0 });
  Object.defineProperties(event, { pointerId: { value: primary ? 1 : 2 }, isPrimary: { value: primary } });
  el.dispatchEvent(event);
}

describe("Unreal video picking", () => {
  it("maps decoded image coordinates and drops clicks in letterbox and pillarbox margins", () => {
    const video = document.createElement("video");
    size(video, 200, 100);
    expect(framePoint(video, 60, 120)).toEqual({ x: .25, y: .5 });
    expect(framePoint(video, 60, 69)).toBeNull();
    expect(framePoint(video, 60, 170)).toBeNull();
    size(video, 100, 200);
    expect(framePoint(video, 110, 70)).toEqual({ x: .5, y: .25 });
    expect(framePoint(video, 59, 120)).toBeNull();
    size(video, 0, 0);
    expect(framePoint(video, 110, 120)).toBeNull();
  });

  it("cancels drag, multitouch and removed listeners before they can select an object", () => {
    const el = document.createElement("div");
    const v = el.appendChild(document.createElement("video"));
    size(v, 200, 100);
    const select = vi.fn();
    const stop = listenForFramePick(el, select);
    pointer(v, "pointerdown", 60, 120);
    pointer(v, "pointermove", 120, 120);
    pointer(v, "pointerup", 60, 120);
    pointer(v, "pointerdown", 60, 120);
    pointer(v, "pointerdown", 70, 120, false);
    pointer(v, "pointerup", 60, 120);
    pointer(v, "pointerdown", 60, 69);
    pointer(v, "pointerup", 60, 71);
    stop();
    pointer(v, "pointerdown", 60, 120);
    pointer(v, "pointerup", 60, 120);
    expect(select).not.toHaveBeenCalled();
  });

  it("opens only the current revision for this player's most recent native pick", async () => {
    const props = { selectedPlotId: "summit-0", select: vi.fn(), openPiece: vi.fn(), focus: null, say: (k: string) => k };
    const site: WorldSite = { plotId: "summit-0", stage: "active", workers: 1, pieces: [{ id: "private-revision-a", label: "Local title A", kind: "change" }] };
    const view = render(<UnrealWorld {...props} sites={[site]} />);
    await waitFor(() => expect(fake.send).toHaveBeenCalled());
    const first = fake.send.mock.calls.at(-1)![0].sites[0].pieces[0].handle;
    expect(first).toMatch(/^[a-f0-9-]{36}$/);
    expect(JSON.stringify(fake.send.mock.calls)).not.toContain("private-revision");
    const video = view.container.querySelector("video")!;
    size(video, 200, 100);
    const tap = () => {
      pointer(video, "pointerdown", 60, 120);
      pointer(video, "pointerup", 60, 120);
      return fake.send.mock.calls.at(-1)![0].pick;
    };
    const sendResponse = (fields: object) => fake.response!(JSON.stringify({ protocol: "fjord/1", ...fields }));
    const stale = tap(), newer = tap();
    expect(newer).toMatchObject({ x: .25, y: .5 });
    sendResponse({ handle: first, requestId: stale.requestId });
    sendResponse({ plot: "summit-0", requestId: "another-client" });
    sendResponse({ handle: first });
    expect(props.openPiece).not.toHaveBeenCalled();
    expect(props.select).not.toHaveBeenCalled();
    sendResponse({ handle: first, requestId: newer.requestId });
    sendResponse({ handle: first, requestId: newer.requestId });
    expect(props.openPiece).toHaveBeenCalledExactlyOnceWith("summit-0", "private-revision-a");

    const inFlight = tap();
    view.rerender(<UnrealWorld {...props} sites={[{ ...site, pieces: [{ id: "private-revision-b", label: "Local title B", kind: "change" }] }]} />);
    const second = fake.send.mock.calls.at(-1)![0].sites[0].pieces[0].handle;
    expect(second).not.toEqual(first);
    sendResponse({ handle: first, requestId: inFlight.requestId });
    expect(props.openPiece).toHaveBeenCalledTimes(1);
    const selectPlot = tap();
    sendResponse({ plot: "summit-0", requestId: selectPlot.requestId });
    expect(props.select).toHaveBeenCalledExactlyOnceWith("summit-0");
    const disconnected = tap();
    act(() => fake.events.get("webRtcDisconnected")!());
    sendResponse({ handle: second, requestId: disconnected.requestId });
    expect(props.openPiece).toHaveBeenCalledTimes(1);
  });

  it("labels the current physical workpiece with local text inside the decoded frame only", async () => {
    const props = { selectedPlotId: "summit-0", select: vi.fn(), openPiece: vi.fn(), focus: null, say: (k: string) => k };
    const site: WorldSite = { plotId: "summit-0", stage: "complete", workers: 0,
      pieces: [{ id: "version-1", label: "Private inspection report", kind: "document" }] };
    const sites = [site, { ...site, plotId: "harbor-0", pieces: [{ ...site.pieces[0], id: "version-2", label: "Private dock layout" }] }];
    const view = render(<UnrealWorld {...props} sites={sites} />);
    await waitFor(() => expect(fake.send).toHaveBeenCalled());
    const video = view.container.querySelector("video")!;
    const host = view.getByTestId("alpine-world");
    Object.defineProperty(host, "getBoundingClientRect", { value: () => ({ left: 10, top: 20, width: 200, height: 200 }) });
    size(video, 200, 100);
    const sent = fake.send.mock.calls.at(-1)![0].sites;
    expect(JSON.stringify(sent)).not.toMatch(/Private|version-/);
    const a = sent[0].pieces[0].handle, b = sent[1].pieces[0].handle;
    const mark = (markers: unknown[]) => act(() => fake.response!(JSON.stringify({protocol:"fjord/1", markers})));
    const label = () => view.queryByTestId("alpine-world-tag");
    mark([{handle:"foreign",x:.5,y:.5}, {handle:b,x:.5,y:.5}, {handle:a,x:1.2,y:.5}, {handle:a,x:null,y:.5}]);
    expect(label()).toBeNull();
    mark([{handle:a,x:.25,y:.75,label:"Untrusted packet title"}, {handle:b,x:.5,y:.5}]);
    expect(label()?.textContent).toBe("Private inspection report");
    expect(label()?.style.left).toBe("25%");
    expect(label()?.style.top).toBe("75%");
    expect(label()?.parentElement?.style.height).toBe("50%");
    expect(label()?.parentElement?.style.top).toBe("25%");
    size(video, 100, 200);
    act(() => video.dispatchEvent(new Event("resize")));
    expect(label()?.parentElement?.style.width).toBe("50%");
    expect(label()?.parentElement?.style.left).toBe("25%");
    view.rerender(<UnrealWorld {...props} selectedPlotId="harbor-0" sites={sites} />);
    expect(label()?.textContent).toBe("Private dock layout");
    mark([]);
    expect(label()).toBeNull();
    mark([{handle:b,x:.5,y:.5}]);
    act(() => fake.events.get("webRtcDisconnected")!());
    expect(label()).toBeNull();
    expect(props.openPiece).not.toHaveBeenCalled();
  });
});
