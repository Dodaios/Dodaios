import { useEffect, useMemo, useRef, useState } from "react";

import {
  cancelPendingCanvasRelease,
  createFullscreenQuad,
  mountAnimatedCanvas,
  webglAvailable,
} from "@/components/home/webglQuad";
import {
  PET_STATE_INDEX,
  resolveShaderPetSource,
  validateShaderSource,
} from "@/components/pets/shaderPetRegistry";
import { useOnScreen } from "@/components/pets/PetSprite";
import { releaseWebglContext } from "@/hooks/useWebglSurface";
import type { PetState } from "@/lib/petStates";
import type { ShaderPet } from "@/lib/petsApi";
import { cn } from "@/lib/utils";
import { readVoiceInputLevel } from "@/lib/voiceInputLevel";
import { voiceOutputLevelRef } from "@/lib/voiceOutputLevel";

const MAX_SHADER_CANVAS_PX = 384;
const STATIC_TIME_S = 2.4;

function readLiveVoice(now: number, override?: number): number {
  if (typeof override === "number" && Number.isFinite(override)) {
    return Math.min(1, Math.max(0, override));
  }
  return Math.min(1, Math.max(0, voiceOutputLevelRef.current ?? 0, readVoiceInputLevel(now)));
}

/**
 * Procedural WebGL fragment shader pet renderer.
 *
 * Supplies `u_time`, `u_resolution`, `u_voice`, and `u_state` uniforms over a
 * transparent alpha canvas, respects `prefers-reduced-motion` and off-screen
 * visibility, validates `.frag`/`.glsl` source before compilation, and hands
 * the WebGL context back on unmount (`releaseWebglContext` / AP-32).
 */
export function ShaderPetCanvas({
  pet,
  state,
  size,
  voiceLevel,
  label,
  className,
}: {
  pet: ShaderPet;
  state: PetState;
  size: number;
  /** Optional explicit voice intensity [0..1]; defaults to live mic/playback level. */
  voiceLevel?: number;
  /** Accessible name; decorative without one. */
  label?: string;
  className?: string;
}) {
  const boxRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const onScreen = useOnScreen(boxRef);

  const validated = useMemo(() => {
    const raw = resolveShaderPetSource(pet);
    if (!raw) {
      return { ok: false as const, error: "Missing shader source." };
    }
    return validateShaderSource(raw);
  }, [pet]);

  const [webglReady, setWebglReady] = useState(() => webglAvailable());
  const stateRef = useRef<PetState>(state);
  const voiceRef = useRef<number | undefined>(voiceLevel);
  const onScreenRef = useRef(onScreen);

  useEffect(() => {
    stateRef.current = state;
    voiceRef.current = voiceLevel;
    onScreenRef.current = onScreen;
  }, [state, voiceLevel, onScreen]);

  const shaderSource = validated.ok ? validated.value : null;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !shaderSource || !webglReady) return;

    cancelPendingCanvasRelease(canvas);
    const dpr = typeof window !== "undefined" ? Math.min(window.devicePixelRatio || 1, 2) : 1;
    const quad = createFullscreenQuad(canvas, shaderSource, {
      label: `shader-pet:${pet.id}`,
      resolution: dpr,
      maxWidth: MAX_SHADER_CANVAS_PX,
    });
    if (!quad) {
      releaseWebglContext(canvas);
      setWebglReady(false);
      return;
    }

    const uTime = quad.uniform("u_time");
    const uResolution = quad.uniform("u_resolution");
    const uVoice = quad.uniform("u_voice");
    const uState = quad.uniform("u_state");
    let elapsed = STATIC_TIME_S;
    let smoothedVoice = 0;

    const draw = (t: number, voice: number) => {
      if (!quad.beginFrame()) return;
      const { gl } = quad;
      if (uTime) gl.uniform1f(uTime, t);
      if (uResolution) gl.uniform2f(uResolution, canvas.width || size, canvas.height || size);
      if (uVoice) gl.uniform1f(uVoice, voice);
      if (uState) gl.uniform1f(uState, PET_STATE_INDEX[stateRef.current] ?? 0);
      quad.drawFrame();
    };

    const controller = mountAnimatedCanvas(
      canvas,
      {
        resize: (w, h) => quad.resize(w || size, h || size),
        readTheme: () => {
          /* Shaders respond to u_state & transparent background directly. */
        },
        drawStatic: () => {
          draw(STATIC_TIME_S, readLiveVoice(0, voiceRef.current));
        },
        step: (dt, now) => {
          if (!onScreenRef.current) {
            return true;
          }
          const targetVoice = readLiveVoice(now, voiceRef.current);
          smoothedVoice += (targetVoice - smoothedVoice) * Math.min(1, dt * 10);
          elapsed += dt;
          draw(elapsed, smoothedVoice);
          return true;
        },
        dispose: () => quad.dispose(),
      },
      () => setWebglReady(false),
    );

    return () => {
      controller.unmount();
    };
  }, [pet.id, shaderSource, size, webglReady]);

  const showCanvas = Boolean(shaderSource && webglReady);

  return (
    <div
      ref={boxRef}
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      data-testid="pet-shader"
      data-pet-id={pet.id}
      data-state={state}
      data-renderer={showCanvas ? "webgl" : "fallback"}
      className={cn("relative shrink-0 overflow-hidden rounded-full", className)}
      style={{ width: size, height: size }}
    >
      {showCanvas ? (
        <canvas
          ref={canvasRef}
          width={size}
          height={size}
          className="block h-full w-full bg-transparent"
        />
      ) : (
        <div
          data-testid="pet-shader-fallback"
          className="h-full w-full rounded-full"
          style={{
            background:
              "radial-gradient(circle at 40% 35%, rgba(96, 188, 255, 0.92), rgba(114, 92, 245, 0.55) 55%, rgba(0, 0, 0, 0) 76%)",
          }}
        />
      )}
    </div>
  );
}
