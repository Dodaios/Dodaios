import { useEffect, useLayoutEffect, useMemo, useRef } from "react";
import { useFrame, useThree } from "@react-three/fiber";
import { OrbitControls, RoundedBox } from "@react-three/drei";
import { type Group, type InstancedMesh, Vector3 } from "three";
import type { OrbitControls as Controls } from "three-stdlib";
import { districts, landscape, positions, type Part, type Shape } from "./landscape";
import type { CampusSeat } from "../canopyLink";

function Batch({ shape, parts }: { shape: Shape; parts: Part[] }) {
  const mesh = useRef<InstancedMesh>(null);
  useLayoutEffect(() => {
    const target = mesh.current!;
    parts.forEach(({ matrix, color }, i) => {
      target.setMatrixAt(i, matrix);
      target.setColorAt(i, color);
    });
    target.instanceMatrix.needsUpdate = true;
    if (target.instanceColor) target.instanceColor.needsUpdate = true;
    target.computeBoundingSphere();
  }, [parts]);
  return (
    <instancedMesh ref={mesh} args={[undefined, undefined, parts.length]} castShadow receiveShadow>
      {shape === "box" ? <boxGeometry /> : shape === "column" ? <cylinderGeometry args={[1, 1, 1, 32]} />
        : shape === "cone" ? <coneGeometry args={[1, 1, 9]} /> : <dodecahedronGeometry />}
      <meshStandardMaterial flatShading roughness={.9} />
    </instancedMesh>
  );
}

function Train({ moving, color }: { moving: boolean; color: string }) {
  const group = useRef<Group>(null);
  const invalidate = useThree((s) => s.invalidate);
  useEffect(() => {
    if (!moving) return;
    const timer = window.setInterval(() => invalidate(), 1000 / 24);
    return () => window.clearInterval(timer);
  }, [moving, invalidate]);
  useFrame((_, delta) => {
    if (!moving || !group.current) return;
    group.current.position.x += Math.min(delta, .1) * 2.4;
    if (group.current.position.x > 36) group.current.position.x = -36;
  });
  return (
    <group ref={group} position={[-9, 2.85, -12]}>
      {[-1, 0, 1].map((car) => (
        <group key={car} position-x={car * 3.55}>
          <RoundedBox args={[3.46, 1.18, 1.3]} radius={.25} smoothness={2} castShadow>
            <meshStandardMaterial color="#fff4d8" />
          </RoundedBox>
          <mesh position-y={.08}><boxGeometry args={[3.18, .52, 1.32]} /><meshStandardMaterial color="#253f49" /></mesh>
          <mesh position-y={-.3}><boxGeometry args={[3.29, .16, 1.31]} /><meshStandardMaterial color={color} /></mesh>
          {[-1, 0, 1].map((x) => <mesh key={x} position={[x, .08, 0]}>
            <boxGeometry args={[.07, .54, 1.34]} /><meshStandardMaterial color="#fff4d8" />
          </mesh>)}
        </group>
      ))}
    </group>
  );
}

function Desk({ seat, selected, color }: { seat?: CampusSeat; selected: boolean; color: string }) {
  return (
    <>
      <mesh position-y={.01} receiveShadow><cylinderGeometry args={[1.32, 1.32, .03, 32]} />
        <meshStandardMaterial color={selected ? "#ffd85f" : "#b87a50"} /></mesh>
      <mesh position={[0, .46, -.27]} castShadow><boxGeometry args={[1.65, .9, .55]} /><meshStandardMaterial color="#384c4e" /></mesh>
      <RoundedBox args={[2.3, .15, .95]} radius={.06} position={[0, .98, -.28]} castShadow>
        <meshStandardMaterial color="#fff0d3" />
      </RoundedBox>
      <mesh position={[0, 1.3, -.55]}><boxGeometry args={[.1, .6, .12]} /><meshStandardMaterial color="#273a40" /></mesh>
      <RoundedBox args={[1.46, .83, .11]} radius={.05} position={[0, 1.66, -.53]} castShadow>
        <meshStandardMaterial color="#1e343e" />
      </RoundedBox>
      {[.8, .45, .68, .52].map((w, j) => <mesh key={j} position={[w / 2 - .56, 1.86 - j * .135, -.47]}>
        <boxGeometry args={[w, .055, .02]} /><meshBasicMaterial color={seat?.running ? "#80ffc2" : j % 2 ? color : "#76bfcd"} />
      </mesh>)}
      <mesh position={[0, 1.08, -.02]}><boxGeometry args={[.83, .05, .24]} /><meshStandardMaterial color="#607279" /></mesh>
      <mesh position={[0, .39, .75]} castShadow><cylinderGeometry args={[.4, .27, .7, 16]} /><meshStandardMaterial color={color} /></mesh>
      {seat && <group position={[0, .77, .75]}>
        <RoundedBox args={[.63, .63, .55]} radius={.18} castShadow><meshStandardMaterial color="#faf3df" /></RoundedBox>
        <RoundedBox position-y={.57} args={[.94, .72, .74]} radius={.24} castShadow><meshStandardMaterial color="#fff7ed" /></RoundedBox>
        <RoundedBox position={[0, .57, .29]} args={[.77, .49, .21]} radius={.1}><meshStandardMaterial color="#182c3f" /></RoundedBox>
        {[-1, 1].map((s) => <group key={s}>
          <mesh position={[s * .16, .6, .4]}><capsuleGeometry args={[.042, .08]} /><meshBasicMaterial color={seat.running ? "#77ffba" : "#96dbff"} /></mesh>
          <mesh position={[s * .39, -.02, .08]}><sphereGeometry args={[.125]} /><meshStandardMaterial color={color} /></mesh>
        </group>)}
      </group>}
    </>
  );
}

export interface SceneProps {
  district: number;
  selected: number | null;
  select: (id: number | null) => void;
  seats: CampusSeat[];
  moving: boolean;
  reset: number;
}

export default function Scene({ district, selected, select, seats, moving, reset }: SceneProps) {
  const d = districts[district];
  const parts = useMemo(() => landscape(district), [district]);
  const orbit = useRef<Controls>(null);
  const { camera, size, gl } = useThree();
  useEffect(() => {
    const canvas = gl.domElement;
    canvas.tabIndex = 0;
    const move = (event: KeyboardEvent) => {
      const controls = orbit.current;
      if (!controls || event.altKey || event.ctrlKey || event.metaKey) return;
      const key = event.key.toLowerCase();
      if (!["a", "d", "w", "s"].includes(key)) return;
      event.preventDefault();
      const direction = camera.getWorldDirection(new Vector3());
      direction.y = 0;
      direction.normalize();
      if (key === "a" || key === "d") direction.cross(camera.up);
      const next = controls.target.clone().addScaledVector(direction, key === "a" || key === "s" ? -.55 : .55);
      next.x = Math.max(-9, Math.min(9, next.x));
      next.z = Math.max(-7, Math.min(9, next.z));
      camera.position.add(next.clone().sub(controls.target));
      controls.target.copy(next);
      controls.update();
    };
    canvas.addEventListener("keydown", move);
    return () => canvas.removeEventListener("keydown", move);
  }, [camera, gl]);
  const narrow = Math.max(1, 1.45 * size.height / size.width);
  useLayoutEffect(() => {
    const controls = orbit.current;
    if (!controls) return;
    const [x, z] = selected === null ? [0, 0] : positions[selected];
    const target = new Vector3(x, selected === null ? .9 : z < 0 ? 2.2 : 1.6, z);
    controls.target.copy(target);
    const offset = selected === null ? new Vector3(8, 13, 21) : new Vector3(2.1, 2.3, 5.2);
    camera.position.copy(target).addScaledVector(offset, Math.min(1.7, narrow));
    controls.update();
  }, [camera, narrow, selected, reset, district]);
  return (
    <>
      <color attach="background" args={[d.sky]} />
      <fog attach="fog" args={[d.sky, 28, 72]} />
      <hemisphereLight args={["#fff6ed", "#b3cef0", 1.65]} />
      <directionalLight position={[-12, 18, 9]} intensity={2.25} color="#fff1d8" castShadow
        shadow-mapSize={[1024, 1024]} shadow-camera-left={-15} shadow-camera-right={15}
        shadow-camera-top={15} shadow-camera-bottom={-15} shadow-normalBias={.035} />
      <mesh rotation-x={-Math.PI / 2} position-y={-1.1} receiveShadow>
        <planeGeometry args={[180, 180]} /><meshStandardMaterial color={d.water} roughness={.58} />
      </mesh>
      {(Object.keys(parts) as Shape[]).map((shape) => <Batch key={shape} shape={shape} parts={parts[shape]} />)}
      <Train moving={moving} color={d.trim} />
      {positions.map(([x, z], i) => (
        <group key={i} visible={selected === null || selected >= 3 || i < 3} position={[x, z < 0 ? 1.03 : .43, z]} onClick={(event) => {
          if (event.delta <= 5) { event.stopPropagation(); select(i); }
        }}>
          <Desk color={d.trim} selected={selected === i} seat={seats[i]} />
        </group>
      ))}
      <OrbitControls ref={orbit} enablePan={false} minDistance={3} maxDistance={48}
        minPolarAngle={.14} maxPolarAngle={1.5} enableDamping />
    </>
  );
}
