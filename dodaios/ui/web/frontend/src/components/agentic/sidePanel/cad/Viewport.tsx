import { useEffect, useRef, useState } from "react";
import * as T from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { useT } from "@/i18n";
import type { Model } from "./model";

type Props = { model: Model; drop: number; reset: number; onSelect: (id: string) => void };

export function Viewport({ model, drop, reset, onSelect }: Props) {
  const mount = useRef<HTMLDivElement>(null);
  const t = useT();
  const [problem, setProblem] = useState("");
  useEffect(() => {
    const host = mount.current!;
    setProblem("");
    let renderer: T.WebGLRenderer;
    try {
      renderer = new T.WebGLRenderer({ antialias: true, alpha: true });
    } catch {
      setProblem("graphics");
      return;
    }
    const canvas = renderer.domElement;
    host.appendChild(canvas);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    const scene = new T.Scene();
    const camera = new T.PerspectiveCamera(36, 1, 0.01, 10000);
    camera.up.set(0, 0, 1);
    const orbit = new OrbitControls(camera, canvas);
    const assembly = new T.Group();
    scene.add(assembly, new T.HemisphereLight(0xffffff, 0xc9d5ed, 1.65));
    const key = new T.DirectionalLight(0xffffff, 2.25);
    key.position.set(4, -3, 7);
    scene.add(key);
    const parts = model.meshes.map(({ vertices, faces }, i) => {
      const geometry = new T.BufferGeometry();
      geometry.setAttribute("position", new T.Float32BufferAttribute(vertices.flat(), 3));
      geometry.setIndex(faces.flat());
      const color = model.design.parts[i]?.color;
      const mesh = new T.Mesh(geometry, new T.MeshStandardMaterial({
        color: /^#[a-f0-9]{6}$/i.test(color) ? color : 0x73a5cf, flatShading: true, roughness: 0.53,
      }));
      assembly.add(mesh);
      return mesh;
    });
    const box = new T.Box3().setFromObject(assembly);
    const origin = box.getCenter(new T.Vector3());
    origin.z = box.min.z;
    const size = box.getSize(new T.Vector3());
    const span = Math.max(size.length(), 0.1);
    parts.forEach(m => m.geometry.translate(-origin.x, -origin.y, -origin.z));
    const grid = new T.GridHelper(span * 6, 60, 0x8196ae, 0x8196ae);
    grid.rotation.x = Math.PI / 2;
    grid.position.z = -span * 0.001;
    grid.material.transparent = true;
    grid.material.opacity = 0.19;
    scene.add(grid);
    orbit.target.z = size.z / 2;
    camera.near = span / 1000;
    camera.far = span * 100;
    orbit.minDistance = span / 12;
    orbit.maxDistance = span * 12;
    const draw = () => renderer.render(scene, camera);
    const resize = () => {
      const { clientWidth: w, clientHeight: h } = host;
      if (!w || !h) return;
      renderer.setSize(w, h);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      camera.position.set(1, -1.5, 1.35).setLength(span * 1.65 / Math.min(1, camera.aspect)).add(orbit.target);
      orbit.update();
      draw();
    };
    const observer = new ResizeObserver(resize);
    observer.observe(host);
    orbit.addEventListener("change", draw);
    const start = new T.Vector2();
    canvas.onpointerdown = e => { start.set(e.clientX, e.clientY); };
    canvas.onpointerup = e => {
      if (start.distanceTo(new T.Vector2(e.clientX, e.clientY)) > 4) return;
      const rect = canvas.getBoundingClientRect();
      const ray = new T.Raycaster();
      ray.setFromCamera(new T.Vector2(2 * (e.clientX - rect.left) / rect.width - 1, 1 - 2 * (e.clientY - rect.top) / rect.height), camera);
      const hit = ray.intersectObjects(parts)[0]?.object;
      parts.forEach(m => m.material.emissive.setHex(hit === m ? 0x184362 : 0));
      onSelect(model.design.parts[parts.findIndex(m => m === hit)]?.id ?? "");
      draw();
    };
    let frame = 0;
    let worker: Worker | undefined;
    let timer: number | undefined;
    if (drop) {
      worker = new Worker(new URL("./drop.worker.ts", import.meta.url), { type: "module" });
      const fail = () => { worker?.terminate(); setProblem("failed"); };
      timer = window.setTimeout(fail, 12000);
      worker.onerror = fail;
      worker.onmessage = ({ data }: MessageEvent<number[][]>) => {
        clearTimeout(timer);
        worker?.terminate();
        const begin = performance.now();
        function tick() {
          const i = Math.min(data.length - 1, Math.floor((performance.now() - begin) * 0.12));
          assembly.position.fromArray(data[i]);
          assembly.quaternion.fromArray(data[i], 3);
          draw();
          if (i < data.length - 1) frame = requestAnimationFrame(tick);
        }
        tick();
      };
      worker.postMessage({
        height: span * 0.0003,
        points: parts.map(m => Float32Array.from(m.geometry.attributes.position.array, n => n / 1000)),
      });
    }
    return () => {
      worker?.terminate();
      clearTimeout(timer);
      cancelAnimationFrame(frame);
      observer.disconnect();
      orbit.dispose();
      parts.forEach(m => { m.geometry.dispose(); m.material.dispose(); });
      grid.dispose();
      renderer.dispose();
      canvas.remove();
    };
  }, [model, drop, reset, onSelect]);
  return <div ref={mount} data-own-wheel-zoom className="relative min-h-48 flex-1 overflow-hidden">
    {problem && <p role="alert" className="absolute inset-x-3 top-3 text-sm">{t("ide_side_panel.cad." + problem)}</p>}
  </div>;
}
