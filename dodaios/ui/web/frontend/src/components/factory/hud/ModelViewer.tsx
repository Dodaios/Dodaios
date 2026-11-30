import { useEffect, useRef, useState } from "react";
import { AmbientLight, Box3, Color, DirectionalLight, Group, PerspectiveCamera, Scene, SRGBColorSpace, Vector3, WebGLRenderer } from "three";

import { releaseWebglContext, useWebglSurface } from "@/hooks/useWebglSurface";

import { loadModel } from "../world/models";

/**
 * A produced 3D model on the bench: the delivered file itself, loaded from the
 * thread's folder, turned by dragging. Nothing is added to it and nothing is
 * simplified, so a contour seen here is the model's own.
 *
 * One model per mount: the bench gives each model its own instance (`key`),
 * so the WebGL context is handed back by an unmount and never under the
 * app's live context guard.
 */

export interface ModelViewerProps {
  url: string;
  name: string;
  unavailable: string;
  hint: string;
}

export default function ModelViewer({ url, name, unavailable, hint }: ModelViewerProps) {
  const host = useRef<HTMLDivElement>(null);
  const { generation } = useWebglSurface(host);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const element = host.current;
    if (!element) return;
    setFailed(false);
    const renderer = new WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
    renderer.outputColorSpace = SRGBColorSpace;
    element.appendChild(renderer.domElement);
    const scene = new Scene();
    const camera = new PerspectiveCamera(40, 1, 0.01, 100);
    scene.add(new AmbientLight(0xffffff, 1.1));
    const key = new DirectionalLight(0xfff0dc, 2.4);
    key.position.set(2, 3, 4);
    scene.add(key);
    const rim = new DirectionalLight(new Color(1, 0.5, 0.2), 1.2);
    rim.position.set(-3, -1, -2);
    scene.add(rim);
    const turn = new Group();
    scene.add(turn);

    let live = true;
    let frame = 0;
    let dragging = false;
    let yaw = 0.6;
    let pitch = 0.25;
    let distance = 3;
    const draw = () => {
      const width = Math.max(1, element.clientWidth);
      const height = Math.max(1, element.clientHeight);
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      camera.position.set(Math.sin(yaw) * Math.cos(pitch) * distance, Math.sin(pitch) * distance, Math.cos(yaw) * Math.cos(pitch) * distance);
      camera.lookAt(0, 0, 0);
      renderer.render(scene, camera);
    };
    const tick = () => {
      if (!live) return;
      frame = requestAnimationFrame(tick);
      if (!dragging) yaw += 0.004;
      draw();
    };
    loadModel(url, name).then((model) => {
      if (!live) return;
      // Centre it and bring it to one size, so every model fills the view.
      const box = new Box3().setFromObject(model);
      const size = box.getSize(new Vector3());
      const centre = box.getCenter(new Vector3());
      const scale = 1.6 / Math.max(size.x, size.y, size.z, 1e-6);
      model.position.sub(centre);
      turn.scale.setScalar(scale);
      turn.add(model);
      frame = requestAnimationFrame(tick);
    }, () => { if (live) setFailed(true); });

    const down = () => { dragging = true; };
    const up = () => { dragging = false; };
    const move = (event: PointerEvent) => {
      if (!dragging) return;
      yaw -= event.movementX * 0.008;
      pitch = Math.max(-1.3, Math.min(1.3, pitch + event.movementY * 0.008));
    };
    const wheel = (event: WheelEvent) => {
      event.preventDefault();
      distance = Math.max(1.2, Math.min(8, distance * (event.deltaY > 0 ? 1.1 : 0.9)));
    };
    element.addEventListener("pointerdown", down);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointermove", move);
    element.addEventListener("wheel", wheel, { passive: false });
    return () => {
      live = false;
      cancelAnimationFrame(frame);
      element.removeEventListener("pointerdown", down);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointermove", move);
      element.removeEventListener("wheel", wheel);
      renderer.dispose();
      releaseWebglContext(renderer.domElement);
      renderer.domElement.remove();
    };
  }, [url, name, generation]);

  if (failed) return <p className="factory-empty">{unavailable}</p>;
  return (
    <div className="relative h-full w-full">
      <div ref={host} data-testid="factory-bench-model" data-own-wheel-zoom className="h-full w-full cursor-grab touch-none" />
      <p className="pointer-events-none absolute bottom-2 left-0 right-0 text-center text-[11px] opacity-60">{hint}</p>
    </div>
  );
}
