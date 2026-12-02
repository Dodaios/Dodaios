import { afterEach, expect, it } from "vitest";

import { Controls } from "./controls";

/**
 * The world reads the keys it has, and the keys nobody has: after a click on
 * empty page space the page body holds the keyboard, and W must still walk.
 * A text field keeps its own keys.
 */

const made: Controls[] = [];
afterEach(() => {
  made.splice(0).forEach((controls) => controls.dispose());
  document.body.innerHTML = "";
});

function world(): { host: HTMLElement; controls: Controls } {
  const host = document.createElement("div");
  const canvas = document.createElement("canvas");
  host.appendChild(canvas);
  document.body.appendChild(host);
  // jsdom lays nothing out: the world counts as on screen.
  host.getClientRects = () => [{}] as unknown as DOMRectList;
  const nothing = () => undefined;
  const controls = new Controls(host, canvas, { interact: nothing, rideOn: nothing, replay: nothing, toggleView: nothing, handheld: nothing, lookChanged: nothing });
  made.push(controls);
  return { host, controls };
}

const press = (target: EventTarget, code: string, type: "keydown" | "keyup" = "keydown") =>
  target.dispatchEvent(new KeyboardEvent(type, { code, bubbles: true }));

it("walks on a key pressed while the page body has the keyboard, and takes the keyboard", () => {
  const { host, controls } = world();
  host.blur();
  press(document.body, "KeyW");
  expect(controls.read().forward).toBe(1);
  expect(document.activeElement).toBe(host);
  press(document.body, "KeyW", "keyup");
  press(host, "KeyW", "keyup");
  expect(controls.read().forward).toBe(0);
});

it("leaves the keys of a text field alone", () => {
  const { controls } = world();
  const field = document.createElement("input");
  document.body.appendChild(field);
  field.focus();
  press(field, "KeyW");
  expect(controls.read().forward).toBe(0);
});

it("reads Space as a jump input and releases it on keyup", () => {
  const { host, controls } = world();
  press(host, "Space");
  expect(controls.read().jump).toBe(true);
  press(host, "Space", "keyup");
  expect(controls.read().jump).toBe(false);
});

it("reads no stray key while the world is not on screen", () => {
  const { host, controls } = world();
  host.getClientRects = () => [] as unknown as DOMRectList;
  host.blur();
  press(document.body, "KeyW");
  expect(controls.read().forward).toBe(0);
});
