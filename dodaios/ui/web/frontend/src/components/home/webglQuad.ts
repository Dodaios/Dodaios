import { releaseWebglContext } from "@/hooks/useWebglSurface";
import { isWindowPaused, subscribeWindowActivity } from "@/lib/windowActivity";

/** Shared full-screen vertex shader for 2D fragment-only WebGL surfaces. */
const FULLSCREEN_VERTEX = `
attribute vec2 aPos;
varying vec2 vUv;
void main() {
  vUv = aPos * 0.5 + 0.5;
  gl_Position = vec4(aPos, 0.0, 1.0);
}
`;

export function webglAvailable(): boolean {
  return typeof window !== "undefined" && typeof window.WebGLRenderingContext !== "undefined";
}

export function prefersReducedMotion(): boolean {
  return (
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

/** Deferred context release handles so StrictMode remounts reuse the same context. */
const pendingReleases = new Map<HTMLCanvasElement, number>();

export function cancelPendingCanvasRelease(canvas: HTMLCanvasElement): void {
  const pending = pendingReleases.get(canvas);
  if (pending !== undefined) {
    window.clearTimeout(pending);
    pendingReleases.delete(canvas);
  }
}

export function scheduleCanvasRelease(canvas: HTMLCanvasElement): void {
  pendingReleases.set(
    canvas,
    window.setTimeout(() => {
      pendingReleases.delete(canvas);
      releaseWebglContext(canvas);
    }, 0),
  );
}

/** Observe canvas resize, document theme switches, and WebGL context loss. */
export function observeCanvasSurface(
  canvas: HTMLCanvasElement,
  handlers: {
    onResize: () => void;
    onTheme: () => void;
    onContextLost: () => void;
  },
): () => void {
  const resizeObserver =
    typeof ResizeObserver !== "undefined" ? new ResizeObserver(handlers.onResize) : null;
  resizeObserver?.observe(canvas);
  const themeObserver =
    typeof MutationObserver !== "undefined" ? new MutationObserver(handlers.onTheme) : null;
  themeObserver?.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class", "style", "data-theme"],
  });
  const onLost = (event: Event) => {
    event.preventDefault();
    handlers.onContextLost();
  };
  canvas.addEventListener("webglcontextlost", onLost);
  return () => {
    resizeObserver?.disconnect();
    themeObserver?.disconnect();
    canvas.removeEventListener("webglcontextlost", onLost);
  };
}

export interface AnimatedCanvasSession {
  resize(width: number, height: number): boolean;
  readTheme(): void;
  drawStatic(): void;
  /** Advance one frame; return true to keep animating, false to go idle. */
  step(dt: number, now: number): boolean;
  dispose(): void;
}

/**
 * Drive a requestAnimationFrame WebGL canvas with resize, theme-switch,
 * reduced-motion, context-loss, and StrictMode-safe context release wired once.
 */
export function mountAnimatedCanvas(
  canvas: HTMLCanvasElement,
  session: AnimatedCanvasSession,
  onUnavailable: () => void,
): { wake: () => void; unmount: () => void } {
  const reduced = prefersReducedMotion();
  let last = -1;
  let frame = 0;
  let running = false;

  const tick = (now: number) => {
    if (isWindowPaused() || document.hidden) {
      running = false;
      frame = 0;
      last = -1;
      return;
    }
    const dt = last < 0 ? 0 : Math.min(0.1, (now - last) / 1000);
    last = now;
    if (!session.step(dt, now)) {
      running = false;
      frame = 0;
      return;
    }
    frame = requestAnimationFrame(tick);
  };

  const wake = () => {
    if (reduced || typeof requestAnimationFrame === "undefined") {
      session.readTheme();
      session.drawStatic();
      return;
    }
    if (running || isWindowPaused() || document.hidden) return;
    running = true;
    last = -1;
    frame = requestAnimationFrame(tick);
  };

  const fit = () => {
    const box = canvas.getBoundingClientRect();
    if (session.resize(box.width, box.height) && !running) session.drawStatic();
  };

  session.readTheme();
  fit();
  session.drawStatic();
  wake();

  const unsubActivity = subscribeWindowActivity(() => {
    if (isWindowPaused() || document.hidden) {
      if (frame) cancelAnimationFrame(frame);
      frame = 0;
      running = false;
      last = -1;
    } else {
      wake();
    }
  });

  const detach = observeCanvasSurface(canvas, {
    onResize: fit,
    onTheme: () => {
      session.readTheme();
      if (!running) session.drawStatic();
    },
    onContextLost: () => {
      cancelAnimationFrame(frame);
      running = false;
      onUnavailable();
    },
  });

  return {
    wake,
    unmount() {
      unsubActivity();
      cancelAnimationFrame(frame);
      running = false;
      detach();
      session.dispose();
      scheduleCanvasRelease(canvas);
    },
  };
}

export interface FullscreenQuad {
  readonly gl: WebGLRenderingContext;
  uniform(name: string): WebGLUniformLocation | null;
  resize(cssWidth: number, cssHeight: number): boolean;
  size(): { width: number; height: number };
  beginFrame(): boolean;
  drawFrame(): void;
  dispose(): void;
}

function compileShader(
  gl: WebGLRenderingContext,
  type: number,
  source: string,
  label: string,
): WebGLShader | null {
  const shader = gl.createShader(type);
  if (!shader) return null;
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS) && !gl.isContextLost()) {
    console.warn(`[${label}] shader failed to compile:`, gl.getShaderInfoLog(shader));
    gl.deleteShader(shader);
    return null;
  }
  return shader;
}

/**
 * Create a single-triangle WebGL 1 full-screen surface for procedural fragment
 * shaders. Callers release the underlying context with `scheduleCanvasRelease`
 * (which invokes `releaseWebglContext`) on unmount — AP-32.
 */
export function createFullscreenQuad(
  canvas: HTMLCanvasElement,
  fragmentSource: string,
  options: { label: string; resolution: number; maxWidth: number },
): FullscreenQuad | null {
  let gl: WebGLRenderingContext | null = null;
  try {
    gl = canvas.getContext("webgl", {
      alpha: true,
      premultipliedAlpha: true,
      antialias: false,
      depth: false,
      stencil: false,
      preserveDrawingBuffer: false,
      powerPreference: "low-power",
    });
  } catch (err) {
    console.warn(`[${options.label}] WebGL context unavailable:`, err);
    return null;
  }
  if (!gl || gl.isContextLost()) return null;

  const vs = compileShader(gl, gl.VERTEX_SHADER, FULLSCREEN_VERTEX, options.label);
  const fs = compileShader(gl, gl.FRAGMENT_SHADER, fragmentSource, options.label);
  const program = gl.createProgram();
  if (!vs || !fs || !program) return null;
  gl.attachShader(program, vs);
  gl.attachShader(program, fs);
  gl.linkProgram(program);
  gl.deleteShader(vs);
  gl.deleteShader(fs);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    if (!gl.isContextLost()) {
      console.warn(`[${options.label}] shader program failed to link:`, gl.getProgramInfoLog(program));
    }
    gl.deleteProgram(program);
    return null;
  }

  const buffer = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  const aPos = gl.getAttribLocation(program, "aPos");

  const ctx = gl;
  let cssWidth = 1;
  let cssHeight = 1;

  return {
    gl: ctx,
    uniform(name) {
      return ctx.getUniformLocation(program, name);
    },
    resize(width, height) {
      const scale = Math.min(options.resolution, options.maxWidth / Math.max(width, 1));
      const w = Math.max(1, Math.round(width * scale));
      const h = Math.max(1, Math.round(height * scale));
      cssWidth = Math.max(width, 1);
      cssHeight = Math.max(height, 1);
      if (canvas.width === w && canvas.height === h) return false;
      canvas.width = w;
      canvas.height = h;
      return true;
    },
    size() {
      return { width: cssWidth, height: cssHeight };
    },
    beginFrame() {
      if (ctx.isContextLost()) return false;
      ctx.viewport(0, 0, canvas.width, canvas.height);
      ctx.useProgram(program);
      ctx.bindBuffer(ctx.ARRAY_BUFFER, buffer);
      ctx.enableVertexAttribArray(aPos);
      ctx.vertexAttribPointer(aPos, 2, ctx.FLOAT, false, 0, 0);
      return true;
    },
    drawFrame() {
      ctx.clearColor(0, 0, 0, 0);
      ctx.clear(ctx.COLOR_BUFFER_BIT);
      ctx.drawArrays(ctx.TRIANGLES, 0, 3);
    },
    dispose() {
      if (ctx.isContextLost()) return;
      ctx.deleteBuffer(buffer);
      ctx.deleteProgram(program);
    },
  };
}
