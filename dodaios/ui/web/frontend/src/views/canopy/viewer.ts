import {
  Color, DirectionalLight, Euler, Frustum, Group, HemisphereLight, Matrix4, InstancedMesh, Mesh,
  PerspectiveCamera, Scene, Vector3, WebGLRenderer,
} from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { MeshoptDecoder } from "three/examples/jsm/libs/meshopt_decoder.module.js";

const layers = import.meta.glob("../../assets/canopy/*.glb", { eager: true, query: "?url", import: "default" });
interface Shot { eye: number[]; target: number[]; lens: number }
interface Site { layers: string[]; views: { hero: Shot }; sun: (number | number[])[] }

function release(group: Group) {
  group.traverse((node) => {
    if (node instanceof InstancedMesh) node.dispose();
    if (node instanceof Mesh) {
      node.geometry.dispose();
      for (const material of [node.material].flat()) material.dispose();
    }
  });
}

export function createViewer(canvas: HTMLCanvasElement, site: Site) {
  const abort = new AbortController();
  const renderer = new WebGLRenderer({ canvas, antialias: true });
  const scene = new Scene();
  scene.background = new Color(0xc8dce6);
  const [power, tint, angles] = site.sun;
  const sun = new DirectionalLight(new Color().fromArray(tint as number[]), Number(power) * .38);
  const [x, y, z] = (angles as number[]).map((a) => a * Math.PI / 180);
  sun.position.set(0, 0, 1).applyEuler(new Euler(x, y, z)).applyAxisAngle(new Vector3(1, 0, 0), -Math.PI / 2);
  scene.add(sun, new HemisphereLight(0xfffaff, 0xe9dbc6, 2.1));
  const camera = new PerspectiveCamera(45, 1, .05, 5000);
  const controls = new OrbitControls(camera, canvas);
  controls.minDistance = .2;
  controls.maxDistance = 650;
  let lens = site.views.hero.lens;
  // Linked forest and crew meshes span the entire district. Cull each copy
  // against the authored camera instead of drawing the whole forest indoors.
  const batches: { mesh: InstancedMesh; matrices: Float32Array }[] = [];
  const frustum = new Frustum();
  const projection = new Matrix4();
  const matrix = new Matrix4();
  function render() {
    frame = 0;
    camera.near = Math.max(.03, controls.getDistance() / 100);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    frustum.setFromProjectionMatrix(projection.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse));
    for (const { mesh, matrices } of batches) {
      const bounds = mesh.geometry.boundingSphere!;
      const sphere = bounds.clone();
      mesh.count = 0;
      for (let i = 0; i < matrices.length; i += 16) {
        matrix.fromArray(matrices, i).premultiply(mesh.matrixWorld);
        if (!frustum.intersectsSphere(sphere.copy(bounds).applyMatrix4(matrix))) continue;
        mesh.setMatrixAt(mesh.count++, matrix.fromArray(matrices, i));
      }
      mesh.instanceMatrix.needsUpdate = true;
    }
    renderer.render(scene, camera);
  }
  let frame = 0;
  let loaded = false;
  function draw() {
    if (!loaded || frame) return;
    frame = requestAnimationFrame(render);
  }
  function resize() {
    const { clientWidth: width, clientHeight: height } = canvas;
    if (!width || !height) return;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.5));
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.fov = 360 / Math.PI * Math.atan(18 / lens / Math.min(16 / 9, camera.aspect));
    camera.updateProjectionMatrix();
    draw();
  }
  function focus(view: Shot) {
    camera.position.fromArray(view.eye);
    controls.target.fromArray(view.target);
    lens = view.lens;
    controls.update();
    resize();
  }
  const observer = new ResizeObserver(resize);
  observer.observe(canvas);
  controls.addEventListener("change", draw);
  const loader = new GLTFLoader().setMeshoptDecoder(MeshoptDecoder);
  const ready = Promise.all(site.layers.map(async (name) => {
    const url = layers[`../../assets/canopy/${name}.glb`] as string;
    const response = await fetch(url, { signal: abort.signal });
    if (!response.ok) throw new Error(`Canopy ${name}: ${response.status}`);
    const model = await loader.parseAsync(await response.arrayBuffer(), "");
    if (abort.signal.aborted) release(model.scene);
    else scene.add(model.scene);
  })).then(() => {
    if (abort.signal.aborted) return;
    scene.updateMatrixWorld(true);
    scene.traverse((mesh) => {
      if (!(mesh instanceof InstancedMesh)) return;
      mesh.geometry.computeBoundingSphere();
      mesh.frustumCulled = false;
      batches.push({ mesh, matrices: new Float32Array(mesh.instanceMatrix.array) });
    });
    loaded = true;
    focus(site.views.hero);
  });
  return { ready, focus, dispose() {
    abort.abort();
    observer.disconnect();
    controls.dispose();
    cancelAnimationFrame(frame);
    for (const child of scene.children) if (child instanceof Group) release(child);
    renderer.dispose();
  } };
}
