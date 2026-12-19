/**
 * Ctrl + mouse wheel zooms the whole app window, one rung of the same ladder
 * Ctrl + `+` / `-` climbs (see ./appZoom): turned away from you it zooms in,
 * turned towards you it zooms out, the way every browser does it.
 *
 * ## Pressing the wheel instead of Ctrl
 *
 * Pressing the wheel button and then turning the wheel zooms too. People do
 * that in two ways, and both have to work:
 *
 * * they keep the wheel pressed while turning it: every wheel event then
 *   carries the wheel button in `buttons`;
 * * they press it, let go, and turn: the events carry nothing. So a press arms
 *   the wheel for zoom, and it stays armed while the wheel keeps zooming, until
 *   a short pause, another button or a key ends it.
 *
 * A pointer move does not end it. Mouse positions in a page are CSS pixels,
 * and every zoom step rescales them: the hand that did not move would read as
 * having moved after the first step, and the second notch would scroll.
 *
 * A held press ends when an event shows the button up. Chromium reports the
 * held button on wheel events too; WebKit (the macOS WebView) reports none on
 * them, so there a wheel event without it is not taken as a release.
 *
 * On Windows the press itself is cancelled. Otherwise Chromium starts its
 * middle-click auto-scroll on it, which scrolls the page under the pointer
 * instead of zooming it and keeps scrolling until the next click. Elsewhere
 * the press is left alone: on Linux it pastes the selection.
 *
 * ## One step per notch
 *
 * Like Chrome, the wheel steps once per notch, counted in the legacy
 * `wheelDeltaY` unit (120 per notch). Pixels alone miscount it: Windows set to
 * one line per notch reports a third of a normal notch, and a high-resolution
 * wheel splits one notch into many small events. A touchpad pinch reports no
 * notches at all and is measured in pixels.
 *
 * Both measures shrink as the window zooms in: at 110 % the engine reports a
 * notch as 120 / 1.1, rounded to 109 units, and 100 / 1.1 px in single
 * precision, which times 1.1 is a hair under 100. So both are multiplied back
 * by the level, and a notch counts once it reaches nine tenths of one; without
 * that, every step past 100 % took two notches on Windows and macOS.
 *
 * ## Why the app claims the gesture itself
 *
 * The engine would zoom on Ctrl + wheel by itself, off the app's ladder, with
 * no size bubble, not remembered and undone by the next Ctrl + `+`. The
 * desktop shell's page script cancels that zoom only after the event has
 * passed through the page, so the app takes the gesture first and steps its
 * own ladder.
 *
 * ## Surfaces that zoom themselves
 *
 * A whiteboard, a run graph, a team canvas and the clip timeline zoom their own
 * content on Ctrl + wheel and use the wheel button for panning. They carry
 * `data-own-wheel-zoom`, and over them both gestures are theirs: the engine's
 * zoom is still cancelled, but the event goes on to the surface untouched and
 * the window keeps its size.
 *
 * ## Capture phase on the window
 *
 * Terminal panes stop every wheel event from leaving the pane, and xterm reads
 * the wheel for its own scrollback. Listening first, on the window, is the only
 * place that sees Ctrl + wheel over a terminal at all; stopping it there keeps
 * the pane from also scrolling while the window zooms.
 */
import type { AppZoomIntent } from "@/lib/appZoom";

/** Marks an element that zooms its own content on Ctrl + wheel. */
export const OWN_WHEEL_ZOOM_ATTRIBUTE = "data-own-wheel-zoom";

/** `MouseEvent.buttons` bit of the wheel button. */
const WHEEL_BUTTONS_BIT = 4;
/** `MouseEvent.button` of the wheel button. */
const WHEEL_BUTTON = 1;

/**
 * Wheel travel, in screen pixels, that makes one zoom step.
 *
 * A mouse notch reports about 100 px in one event and steps at once. A
 * touchpad pinch or a free-spinning wheel reports a stream of small deltas;
 * stepping on each would race through the whole ladder in one gesture.
 */
export const APP_ZOOM_WHEEL_STEP = 40;

/** `wheelDeltaY` of one wheel notch, on every platform. */
export const WHEEL_NOTCH_UNITS = 120;

/**
 * Screen pixels of one notch. Where the engine also counts notches, pixels
 * step only after this much, so the two measures agree on one step per notch.
 */
const WHEEL_NOTCH_PX = 100;

/**
 * The share of a notch that counts as the whole notch: room for the engine's
 * rounding of a zoomed notch (see "One step per notch"), far from half a notch.
 */
const NOTCH_SHARE = 0.9;

/**
 * How long, in ms, the wheel stays on zoom after the wheel button was let go,
 * counted again from every zoom step. Long enough to move the finger from
 * pressing to turning; short enough that scrolling a moment later scrolls.
 */
export const WHEEL_PRESS_ZOOM_MS = 1500;

export type AppZoomWheelEvent = Pick<WheelEvent, "deltaY" | "ctrlKey" | "metaKey" | "altKey" | "buttons">;

/**
 * The notch travel of this event in `wheelDeltaY` units, signed like `deltaY`
 * (positive towards you), or 0 where the engine counts none (a pinch, a
 * synthetic event).
 */
export function wheelNotchUnits(event: Event): number {
  const legacy = (event as { wheelDeltaY?: unknown }).wheelDeltaY;
  return typeof legacy === "number" && Number.isFinite(legacy) ? -legacy : 0;
}

/**
 * Which zoom step this wheel event asks for, or null for ordinary scrolling.
 * `wheelPressed` is true while a wheel press armed the wheel for zoom.
 *
 * Ctrl alone, on every platform: a touchpad pinch arrives as a wheel event
 * with `ctrlKey` set and no key pressed. Cmd is not a zoom modifier for the
 * wheel anywhere, Win + wheel belongs to the Windows magnifier, and Alt is
 * refused because AltGr arrives as Ctrl + Alt on European keyboards.
 */
export function appZoomWheelIntent(
  event: AppZoomWheelEvent,
  wheelPressed = false,
): Exclude<AppZoomIntent, "reset"> | null {
  const ctrl = event.ctrlKey && !event.metaKey && !event.altKey;
  const wheelHeld = ((event.buttons ?? 0) & WHEEL_BUTTONS_BIT) !== 0;
  if (!ctrl && !wheelHeld && !wheelPressed) return null;
  if (event.deltaY === 0) return null;
  return event.deltaY < 0 ? "in" : "out";
}

export interface AppZoomWheelOptions {
  /**
   * May the app take the gesture from the engine? False where the app cannot
   * zoom the window itself (a shell whose engine has no zoom), so nothing is
   * swallowed there.
   */
  claims: () => boolean;
  /** Is whole-app zoom switched on? When off, Ctrl + wheel does nothing. */
  enabled: () => boolean;
  /**
   * The zoom level now. Wheel deltas are CSS pixels, which shrink as the
   * window zooms in; multiplying by the level measures the travel on the
   * screen, so one notch is one step at 50 % and at 300 % alike.
   */
  level: () => number;
  /** Take one step. The ladder's ends belong to the caller. */
  apply: (intent: Exclude<AppZoomIntent, "reset">) => void;
  /**
   * Cancel the wheel press, so the engine does not start auto-scrolling on
   * it. True on Windows; false on Linux, where the press pastes.
   */
  cancelPress: boolean;
  /** The clock, in ms. Tests pass their own. */
  now?: () => number;
}

function ownsWheelZoom(target: EventTarget | null): boolean {
  return target instanceof Element && target.closest(`[${OWN_WHEEL_ZOOM_ATTRIBUTE}]`) !== null;
}

/** Claim Ctrl + wheel and wheel-press + wheel on `target` (the window) as app zoom; returns the cleanup. */
export function installAppZoomWheel(
  target: Pick<EventTarget, "addEventListener" | "removeEventListener">,
  { claims, enabled, level, apply, cancelPress, now = () => performance.now() }: AppZoomWheelOptions,
): () => void {
  /** Signed travel not yet spent on a step, in screen pixels. */
  let travel = 0;
  /** The same travel counted in notches (`wheelDeltaY` units). */
  let notches = 0;
  /** This engine reports the held wheel button on wheel events (Chromium does, WebKit does not). */
  let wheelCarriesButtons = false;
  /** A wheel press arms the wheel for zoom. */
  let press = false;
  /** The wheel button is down right now. */
  let held = false;
  /** After the button came up: the wheel zooms until this time. */
  let armedUntil = 0;

  const disarm = () => {
    press = false;
    held = false;
  };

  const armed = (): boolean => {
    if (!press) return false;
    if (held || now() <= armedUntil) return true;
    disarm();
    return false;
  };

  const onMouseDown = (event: Event) => {
    const mouse = event as MouseEvent;
    if (mouse.button !== WHEEL_BUTTON) {
      disarm();
      return;
    }
    if (!claims() || !enabled() || ownsWheelZoom(mouse.target)) {
      disarm();
      return;
    }
    // Keeps Chromium from starting its middle-click auto-scroll (see above).
    // `auxclick` still fires, so a wheel click that closes a tab still does.
    if (cancelPress) mouse.preventDefault();
    press = true;
    held = true;
    travel = 0;
    notches = 0;
  };

  const onMouseUp = (event: Event) => {
    if ((event as MouseEvent).button !== WHEEL_BUTTON || !press) return;
    held = false;
    armedUntil = now() + WHEEL_PRESS_ZOOM_MS;
  };

  /** The button came up outside the window: no `mouseup` ever arrived. */
  const releaseMissed = (event: MouseEvent) => held && (event.buttons & WHEEL_BUTTONS_BIT) === 0;

  const onMouseMove = (event: Event) => {
    if (releaseMissed(event as MouseEvent)) disarm();
  };

  const forget = () => {
    travel = 0;
    notches = 0;
  };

  const onWheel = (event: Event) => {
    const wheel = event as WheelEvent;
    if ((wheel.buttons ?? 0) !== 0) wheelCarriesButtons = true;
    if (wheelCarriesButtons && releaseMissed(wheel)) disarm();
    const pressed = armed();
    const intent = appZoomWheelIntent(wheel, pressed);
    if (intent === null || !claims()) {
      forget();
      return;
    }
    // `passive: false` below is what makes this cancel anything: browsers
    // treat wheel listeners on the window as passive unless told otherwise.
    event.preventDefault();
    if (ownsWheelZoom(wheel.target)) {
      forget();
      return;
    }
    event.stopPropagation();
    if (!enabled()) return;
    // Every notch of a released press keeps the wheel on zoom a while longer.
    if (pressed && !held) armedUntil = now() + WHEEL_PRESS_ZOOM_MS;
    // Lines and pages come from devices that already counted in notches.
    if (wheel.deltaMode !== 0) {
      forget();
      apply(intent);
      return;
    }
    // Turning back mid-gesture drops what was banked the other way, so the
    // correction takes effect on the next notch.
    const zoom = Math.max(0.1, level());
    const delta = wheel.deltaY * zoom;
    const units = wheelNotchUnits(wheel) * zoom;
    if (travel !== 0 && Math.sign(travel) !== Math.sign(delta)) forget();
    travel += delta;
    notches += units;
    const counted = units !== 0;
    const stepPx = counted ? WHEEL_NOTCH_PX * NOTCH_SHARE : APP_ZOOM_WHEEL_STEP;
    const stepUnits = WHEEL_NOTCH_UNITS * NOTCH_SHARE;
    if (Math.abs(notches) < stepUnits && Math.abs(travel) < stepPx) return;
    // One step per event, however far a coalesced burst travelled.
    forget();
    apply(intent);
  };

  const capture = { capture: true } as const;
  target.addEventListener("wheel", onWheel, { capture: true, passive: false });
  target.addEventListener("mousedown", onMouseDown, capture);
  target.addEventListener("mouseup", onMouseUp, capture);
  target.addEventListener("mousemove", onMouseMove, { capture: true, passive: true });
  target.addEventListener("keydown", disarm, capture);
  target.addEventListener("blur", disarm);
  return () => {
    target.removeEventListener("wheel", onWheel, capture);
    target.removeEventListener("mousedown", onMouseDown, capture);
    target.removeEventListener("mouseup", onMouseUp, capture);
    target.removeEventListener("mousemove", onMouseMove, capture);
    target.removeEventListener("keydown", disarm, capture);
    target.removeEventListener("blur", disarm);
  };
}
