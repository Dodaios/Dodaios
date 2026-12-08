import type { MoveInput } from "./player";

/**
 * Keys and pointer for the Factory.
 *
 * Looking around works two ways, so it works in every desktop shell: with the
 * pointer captured after a click (where the shell allows it), and by holding
 * a mouse button and dragging (everywhere). The arrow keys turn the view for
 * a person without a mouse. Keys are read only while the world has the
 * keyboard: a text field, an open handheld or another section never moves
 * the person.
 */

export interface ControlActions {
  interact: () => void;
  rideOn: () => void;
  replay: () => void;
  toggleView: () => void;
  handheld: () => void;
  lookChanged: () => void;
}

const LOOK_RAD_PER_PX = 0.0023;
const KEY_TURN_RAD_S = 1.9;

function isTextEntry(target: EventTarget | null): boolean {
  const element = target as HTMLElement | null;
  if (!element || typeof element.closest !== "function") return false;
  return Boolean(element.closest("input, textarea, select, [contenteditable=''], [contenteditable='true']"));
}

export class Controls {
  private readonly held = new Set<string>();
  private lookX = 0;
  private lookY = 0;
  private dragging = false;
  private enabled = true;
  private lastRead = performance.now();
  private readonly input: MoveInput = { forward: 0, strafe: 0, run: false, jump: false, lookYaw: 0, lookPitch: 0 };

  constructor(private readonly host: HTMLElement, private readonly canvas: HTMLCanvasElement, private readonly actions: ControlActions) {
    host.tabIndex = 0;
    host.addEventListener("keydown", this.onKeyDown);
    host.addEventListener("keyup", this.onKeyUp);
    host.addEventListener("blur", this.onBlur);
    window.addEventListener("keydown", this.onStrayKeyDown);
    window.addEventListener("keyup", this.onStrayKeyUp);
    canvas.addEventListener("mousedown", this.onMouseDown);
    window.addEventListener("mouseup", this.onMouseUp);
    window.addEventListener("mousemove", this.onMouseMove);
    document.addEventListener("pointerlockchange", this.onLockChange);
    canvas.addEventListener("contextmenu", this.onContextMenu);
    // The world has the keys from the moment it opens: E gets off the tram without a click first.
    host.focus({ preventScroll: true });
  }

  setEnabled(enabled: boolean): void {
    this.enabled = enabled;
    if (!enabled) {
      this.held.clear();
      this.release();
    }
  }

  /** The pointer is captured for looking. */
  looking(): boolean {
    return document.pointerLockElement === this.canvas;
  }

  /** Give the pointer back (an overlay opens). */
  release(): void {
    this.dragging = false;
    if (document.pointerLockElement === this.canvas) document.exitPointerLock();
  }

  /** The movement asked for since the last frame. */
  read(): MoveInput {
    const now = performance.now();
    const dt = Math.min(0.05, (now - this.lastRead) / 1000);
    this.lastRead = now;
    const key = (...codes: string[]) => codes.some((code) => this.held.has(code));
    const input = this.input;
    input.forward = (key("KeyW") ? 1 : 0) - (key("KeyS") ? 1 : 0);
    input.strafe = (key("KeyD") ? 1 : 0) - (key("KeyA") ? 1 : 0);
    input.run = key("ShiftLeft", "ShiftRight");
    input.jump = key("Space");
    const turn = (key("ArrowRight") ? 1 : 0) - (key("ArrowLeft") ? 1 : 0);
    const tilt = (key("ArrowDown") ? 1 : 0) - (key("ArrowUp") ? 1 : 0);
    input.lookYaw = this.lookX * LOOK_RAD_PER_PX + turn * KEY_TURN_RAD_S * dt;
    input.lookPitch = this.lookY * LOOK_RAD_PER_PX + tilt * KEY_TURN_RAD_S * 0.6 * dt;
    this.lookX = 0;
    this.lookY = 0;
    return input;
  }

  private readonly onKeyDown = (event: KeyboardEvent): void => {
    if (!this.enabled || isTextEntry(event.target) || event.ctrlKey || event.metaKey || event.altKey) return;
    const moves = ["KeyW", "KeyA", "KeyS", "KeyD", "Space", "ShiftLeft", "ShiftRight", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"];
    if (moves.includes(event.code)) {
      this.held.add(event.code);
      event.preventDefault();
      return;
    }
    if (event.repeat) return;
    const action: Record<string, (() => void) | undefined> = {
      KeyE: this.actions.interact, KeyR: this.actions.rideOn, KeyF: this.actions.replay, KeyV: this.actions.toggleView,
      Tab: this.actions.handheld, KeyH: this.actions.handheld,
    };
    const run = action[event.code];
    if (!run) return;
    event.preventDefault();
    event.stopPropagation();
    run();
  };

  private readonly onKeyUp = (event: KeyboardEvent): void => {
    this.held.delete(event.code);
  };

  /** A key nobody has: the page body holds the keyboard. The world takes it and the keyboard. */
  private readonly onStrayKeyDown = (event: KeyboardEvent): void => {
    if (event.target !== document.body || !this.host.isConnected || this.host.getClientRects().length === 0) return;
    this.host.focus({ preventScroll: true });
    this.onKeyDown(event);
  };

  private readonly onStrayKeyUp = (event: KeyboardEvent): void => {
    if (event.target === document.body) this.held.delete(event.code);
  };

  private readonly onBlur = (): void => {
    this.held.clear();
  };

  private readonly onMouseDown = (event: MouseEvent): void => {
    if (!this.enabled) return;
    this.host.focus({ preventScroll: true });
    this.dragging = true;
    if (event.button !== 0 || document.pointerLockElement === this.canvas) return;
    try {
      const asked = this.canvas.requestPointerLock() as unknown;
      // Some shells refuse the capture; dragging still looks around.
      if (asked instanceof Promise) asked.catch(() => undefined);
    } catch {
      // No pointer capture in this shell: dragging still looks around.
    }
  };

  private readonly onMouseUp = (): void => {
    this.dragging = false;
  };

  private readonly onMouseMove = (event: MouseEvent): void => {
    if (!this.enabled) return;
    if (document.pointerLockElement !== this.canvas && !this.dragging) return;
    this.lookX += event.movementX;
    this.lookY += event.movementY;
  };

  private readonly onLockChange = (): void => {
    if (document.pointerLockElement !== this.canvas) this.dragging = false;
    this.actions.lookChanged();
  };

  private readonly onContextMenu = (event: Event): void => {
    event.preventDefault();
  };

  dispose(): void {
    this.host.removeEventListener("keydown", this.onKeyDown);
    this.host.removeEventListener("keyup", this.onKeyUp);
    this.host.removeEventListener("blur", this.onBlur);
    window.removeEventListener("keydown", this.onStrayKeyDown);
    window.removeEventListener("keyup", this.onStrayKeyUp);
    this.canvas.removeEventListener("mousedown", this.onMouseDown);
    window.removeEventListener("mouseup", this.onMouseUp);
    window.removeEventListener("mousemove", this.onMouseMove);
    document.removeEventListener("pointerlockchange", this.onLockChange);
    this.canvas.removeEventListener("contextmenu", this.onContextMenu);
    this.release();
  }
}
