import RAPIER from "@dimforge/rapier3d-compat";

// One rigid assembly. Use a convex hull per part so separate pieces keep their offsets.
self.onmessage = async ({ data }: MessageEvent<{ points: Float32Array[]; height: number }>) => {
  await RAPIER.init();
  const world = new RAPIER.World({ x: 0, y: 0, z: -9.81 });
  try {
    world.timestep = 1 / 120;
    world.lengthUnit = data.height;
    world.createCollider(RAPIER.ColliderDesc.cuboid(100, 100, 0.1).setTranslation(0, 0, -0.1));
    const body = world.createRigidBody(RAPIER.RigidBodyDesc.dynamic().setTranslation(0, 0, data.height));
    for (const points of data.points) {
      const shape = RAPIER.ColliderDesc.convexHull(points);
      if (!shape) throw Error("Invalid hull");
      world.createCollider(shape.setRestitution(0.35), body);
    }
    const frames = [];
    for (let i = 0; i < 240; ++i) {
      world.step();
      const { x, y, z } = body.translation();
      const q = body.rotation();
      frames.push([x * 1000, y * 1000, z * 1000, q.x, q.y, q.z, q.w]);
    }
    self.postMessage(frames);
  } finally {
    world.free();
  }
};
