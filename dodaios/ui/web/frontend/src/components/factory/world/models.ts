import { Mesh, MeshStandardMaterial, type BufferGeometry, type Object3D } from "three";

/**
 * Loads a 3D model an order produced, by its file type. The loaders are
 * fetched only when a model is first shown, so a Factory without models never
 * pays for them.
 *
 * The file is the one the agent's tool exported. Formats that carry no
 * material (STL, PLY, a bare OBJ) get one plain clay-like surface, so the
 * shape reads; nothing else is added.
 */

const loaded = new Map<string, Promise<Object3D>>();

function clay(): MeshStandardMaterial {
  return new MeshStandardMaterial({ color: "#c9b79a", roughness: 0.7, metalness: 0.05 });
}

function meshOf(geometry: BufferGeometry): Object3D {
  if (!geometry.getAttribute("normal")) geometry.computeVertexNormals();
  return new Mesh(geometry, clay());
}

async function read(url: string, extension: string): Promise<Object3D> {
  if (extension === "glb" || extension === "gltf") {
    const { GLTFLoader } = await import("three/examples/jsm/loaders/GLTFLoader.js");
    return (await new GLTFLoader().loadAsync(url)).scene;
  }
  if (extension === "stl") {
    const { STLLoader } = await import("three/examples/jsm/loaders/STLLoader.js");
    return meshOf(await new STLLoader().loadAsync(url));
  }
  if (extension === "ply") {
    const { PLYLoader } = await import("three/examples/jsm/loaders/PLYLoader.js");
    return meshOf(await new PLYLoader().loadAsync(url));
  }
  if (extension === "obj") {
    const { OBJLoader } = await import("three/examples/jsm/loaders/OBJLoader.js");
    const group = await new OBJLoader().loadAsync(url);
    const plain = clay();
    group.traverse((node) => {
      const mesh = node as Mesh;
      if (mesh.isMesh) mesh.material = plain;
    });
    return group;
  }
  throw new Error(`factory: no loader for .${extension}`);
}

/** The model at a URL; `name` is its file name and decides the loader. Each call gets its own copy. */
export function loadModel(url: string, name: string): Promise<Object3D> {
  const extension = name.split(".").pop()?.toLowerCase() ?? "";
  let pending = loaded.get(url);
  if (!pending) {
    pending = read(url, extension);
    loaded.set(url, pending);
    pending.catch(() => loaded.delete(url));
  }
  return pending.then((model) => model.clone(true));
}
