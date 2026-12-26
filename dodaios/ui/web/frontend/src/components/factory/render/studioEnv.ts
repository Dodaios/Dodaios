import {
  BackSide,
  BoxGeometry,
  Color,
  DirectionalLight,
  FogExp2,
  HemisphereLight,
  Mesh,
  MeshBasicMaterial,
  PMREMGenerator,
  Scene,
  type Texture,
  type WebGLRenderer,
} from "three";

/**
 * High-Dynamic-Range Architectural Studio IBL & Real-Time Soft Shadow Rig.
 *
 * Generates a proper multi-softbox architectural PMREM cubemap (4 linear
 * daylight roof skylights + warm machine-bay rim strips + dark floor bounce)
 * and configures calibrated PCFSoft shadows so every robot, gantry, conveyor
 * leg, code slab, and player avatar casts grounded shadows onto the epoxy floor.
 */

export interface StudioLightingRig {
  readonly environment: Texture;
  readonly keyLight: DirectionalLight;
  readonly rimLight: DirectionalLight;
  readonly hemiLight: HemisphereLight;
  dispose(): void;
}

function buildGigafactoryEnvironment(renderer: WebGLRenderer): Texture {
  const envScene = new Scene();
  envScene.background = new Color(0x0d121a);

  // Architectural room shell for realistic specular wall/floor reflections
  const shellGeo = new BoxGeometry(60, 18, 40);
  const shellMat = new MeshBasicMaterial({ color: 0x161d28, side: BackSide });
  envScene.add(new Mesh(shellGeo, shellMat));

  // 4 architectural linear overhead daylight skylights (balanced HDR avoids white-chassis blowout)
  const skyGeo = new BoxGeometry(8, 0.3, 28);
  const skyMat = new MeshBasicMaterial({ color: new Color(2.1, 2.35, 2.65) });
  for (const sx of [-18, -6, 6, 18]) {
    const panel = new Mesh(skyGeo, skyMat);
    panel.position.set(sx, 8.6, 0);
    envScene.add(panel);
  }

  // Subtle warm amber work-bay accent strips on North & South walls
  const stripGeo = new BoxGeometry(48, 0.5, 0.3);
  const stripMat = new MeshBasicMaterial({ color: new Color(1.75, 1.1, 0.45) });
  for (const sz of [-19.4, 19.4]) {
    const strip = new Mesh(stripGeo, stripMat);
    strip.position.set(0, 4.2, sz);
    envScene.add(strip);
  }

  // Cool cyan cleanroom accent bar on East Showcase wall
  const eastGeo = new BoxGeometry(0.3, 3.0, 24);
  const eastMat = new MeshBasicMaterial({ color: new Color(0.45, 1.7, 2.0) });
  const eastBar = new Mesh(eastGeo, eastMat);
  eastBar.position.set(29.4, 3.8, 0);
  envScene.add(eastBar);

  const pmrem = new PMREMGenerator(renderer);
  pmrem.compileEquirectangularShader();
  const rt = pmrem.fromScene(envScene, 0.04);
  pmrem.dispose();

  envScene.traverse((node) => {
    const mesh = node as Mesh;
    mesh.geometry?.dispose();
    if (mesh.material && !Array.isArray(mesh.material)) mesh.material.dispose();
  });

  return rt.texture;
}

export function installStudioLighting(
  scene: Scene,
  renderer: WebGLRenderer,
  shadowMapSize: 0 | 1024 | 2048,
): StudioLightingRig {
  scene.background = new Color("#111722");
  scene.fog = new FogExp2("#111722", 0.0085);

  const environment = buildGigafactoryEnvironment(renderer);
  scene.environment = environment;

  const hemiLight = new HemisphereLight("#c4dbf5", "#242b38", 0.78);
  scene.add(hemiLight);

  // Main overhead architectural skylight key light casting crisp grounded shadows
  const keyLight = new DirectionalLight("#eef5ff", 1.65);
  keyLight.position.set(-10, 22, 12);
  keyLight.target.position.set(2, 0, 0);
  if (shadowMapSize > 0) {
    keyLight.castShadow = true;
    keyLight.shadow.mapSize.set(shadowMapSize, shadowMapSize);
    keyLight.shadow.camera.near = 2;
    keyLight.shadow.camera.far = 64;
    keyLight.shadow.camera.left = -30;
    keyLight.shadow.camera.right = 30;
    keyLight.shadow.camera.top = 20;
    keyLight.shadow.camera.bottom = -20;
    keyLight.shadow.bias = -0.00035;
    keyLight.shadow.normalBias = 0.022;
    keyLight.shadow.radius = 2.4;
  }
  scene.add(keyLight, keyLight.target);

  // Warm industrial cross-rim light to sculpt metallic bevels and robot arms
  const rimLight = new DirectionalLight("#ffd9a8", 0.72);
  rimLight.position.set(22, 12, -16);
  scene.add(rimLight);

  return {
    environment,
    keyLight,
    rimLight,
    hemiLight,
    dispose(): void {
      scene.environment = null;
      environment.dispose();
      keyLight.dispose();
      rimLight.dispose();
      hemiLight.dispose();
    },
  };
}
