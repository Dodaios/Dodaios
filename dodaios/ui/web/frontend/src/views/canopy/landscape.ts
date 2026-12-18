import { Color, Euler, Matrix4, Quaternion, Vector3 } from "three";

export const districts = [
  { name: "Redwood Grove", water: "#459da0", sky: "#ffe3b4", grass: "#9bb650", foliage: ["#18634c", "#348159", "#75a747"], roof: "#275653", trim: "#f39b45" },
  { name: "Rain Circuit", water: "#35648c", sky: "#b2cfe7", grass: "#609686", foliage: ["#194562", "#236979", "#49a398"], roof: "#394768", trim: "#51e4e6" },
  { name: "Foundry Quay", water: "#53828e", sky: "#ffcb99", grass: "#baa368", foliage: ["#964834", "#df6332", "#efa23a"], roof: "#514953", trim: "#ff692e" },
  { name: "Sienna Mesa", water: "#36a7ae", sky: "#ffddb7", grass: "#e7ae6d", foliage: ["#448578", "#7c9b57", "#c5b059"], roof: "#b64c32", trim: "#ffcf63" },
];

export const positions = [-1.25, 1.65].flatMap((z) => [-3.6, 0, 3.6].map((x) => [x, z] as const));
export type Shape = "box" | "column" | "cone" | "rock";
export type Part = { matrix: Matrix4; color: Color };

/** Instance the static scenery by shape so a forest costs the same draws as one tree. */
export function landscape(index: number) {
  const d = districts[index];
  const parts: Record<Shape, Part[]> = { box: [], column: [], cone: [], rock: [] };
  const put = (shape: Shape, color: string, x: number, y: number, z: number,
    w: number, h: number, depth: number, yaw = 0, roll = 0) => {
    const matrix = new Matrix4().compose(new Vector3(x, y, z),
      new Quaternion().setFromEuler(new Euler(0, yaw, roll)), new Vector3(w, h, depth));
    parts[shape].push({ matrix, color: new Color(color) });
  };
  let seed = 134 + index;
  const rand = () => (seed = seed * 16807 % 2147483647) / 2147483647;
  const stone = "#74645a", timber = "#a45f3d", cream = "#ffe4b9", dark = "#263d41";
  put("column", stone, 0, -0.83, 0, 10.7, 1.45, 8.6);
  put("column", d.grass, 0, -0.14, 0, 10.55, .4, 8.45);
  for (let i = 0; i < 145; i++) {
    const a = i * 2.4, r = 1 + rand() * .08;
    put("rock", [stone, "#a69076", "#c5b49b"][i % 3], 10.4 * r * Math.cos(a), -.73,
      8.2 * r * Math.sin(a), .3 + rand(), .35 + rand() * .6, .35 + rand(), a);
  }
  for (let i = 0; i < 250; i++) {
    const x = rand() * 76 - 38, z = rand() * 64 - 32;
    put("box", i % 2 ? "#96d9c9" : "#71c3bf", x, -1.085, z, .18 + rand() * 1.6, .012, .04 + rand() * .065);
  }
  for (let i = 0; i < 50; i++) {
    const a = i * 2.4, r = 35 + rand() * 23, h = 6 + rand() * 16;
    put("cone", ["#617d79", "#799891", "#8c9f8c"][i % 3], Math.sin(a) * r, -2, Math.cos(a) * r, 7 + rand() * 10, h, 11, a);
  }
  const tree = (x: number, z: number, h: number) => {
    put("column", timber, x, h * .26, z, .072 * h, h * .53, .072 * h);
    for (let j = 0; j < 3; j++) {
      const w = h * (.29 - j * .055);
      put(index === 2 ? "rock" : "cone", d.foliage[j], x, h * (.47 + j * .2), z, w, h * .54, w, x);
    }
  };
  for (let i = 0; i < 53; i++) {
    const a = i * 2.4, r = .8 + rand() * .15;
    const x = Math.cos(a) * 10.3 * r, z = Math.sin(a) * 8.2 * r;
    if (z > 1 && Math.abs(x) < 6.4) continue;
    if (index === 3 && i % 3) {
      const height = 1 + rand() * 2.5;
      for (let layer = 0; layer < 4; layer++) {
        const radius = .94 - .08 * layer;
        put("column", ["#a8412e", "#c66137", "#df7942", "#ffc27d"][layer],
          x, (layer + .5) * height / 4, z, radius, height / 4, radius * .85, a);
      }
    } else tree(x, z, (.95 + rand() * 2.6) * (z < -3 ? 1.55 : .85));
  }
  // Timber deck and a stepped landing over the water.
  put("box", timber, 0, .13, 0, 12.2, .38, 8.4);
  put("box", "#bb754b", 0, .7, -1.35, 11.25, .6, 3);
  put("box", "#efbd87", 0, .98, -1.35, 11.25, .08, 3);
  for (let i = 0; i < 42; i++) put("box", i % 3 ? "#e1ad75" : "#eabf86", i * .29 - 5.945, .36, 0, .28, .12, 8.4);
  for (let i = 0; i < 29; i++) {
    const z = 4.38 + i * .34;
    put("box", i % 2 ? "#be7a4c" : "#d49560", 0, .28 - Math.min(i, 3) * .1, z, i < 4 ? 4.5 : 2.7, .19, .32);
    if (i % 4 === 0) for (const x of [-1.35, 1.35]) put("column", dark, x, -.43, z, .14, 1.65, .14);
  }
  for (const side of [-1, 1]) {
    for (let i = 0; i < 21; i++) {
      const x = side * (2.7 + rand() * 4.2), z = 4.6 + rand() * 1.45;
      put("rock", d.foliage[i % 3], x, .23, z, .29 + rand() * .46, .22 + rand() * .5, .47, x);
      put("rock", i % 2 ? cream : d.trim, x, .75, z, .12, .13, .12);
    }
    for (const z of [-3.7, 3.65, 6.3]) {
      const x = side * (z > 5 ? 2 : 5.75);
      put("column", dark, x, 1, z, .065, 1.95, .065);
      put("column", "#fff4ba", x, 2, z, .18, .46, .18);
      put("cone", d.roof, x, 2.32, z, .34, .24, .34);
    }
  }
  // Glazed workshop with an overhanging clerestory.
  for (let i = 0; i < 3; i++) {
    const x = (i - 1) * 3.85;
    const h = i === 1 ? 3.65 : 2.65;
    put("box", "#35585d", x, h / 2 + .42, -3.27, 3.8, h, 1.75);
    for (let j = 0; j < 7; j++) {
      put("box", j % 3 ? "#7bb4b2" : "#ffe7a2", x - 1.6 + j * .53, h / 2 + .6, -2.37, .46, h - .72, .08);
    }
    for (const s of [-1, 1]) put("box", timber, x + s * 1.8, h / 2 + .4, -2.25, .16, h, .22);
    put("box", cream, x, h + .42, -3.2, 4.05, .24, 2.68);
    put("box", d.roof, x, h + .67, -3.2, 4.18, .28, 2.85);
    for (let j = 0; j < 7; j++) put("box", dark, x - 1.8 + .6 * j, h + .84, -3.2, .055, .07, 2.78);
    put("box", d.trim, x, h + .56, -1.76, 4.16, .08, .045);
  }
  // A viaduct on the far shore.
  put("box", dark, 0, 1.95, -12, 78, .43, 1.5);
  put("box", cream, 0, 2.17, -12, 78, .16, 1.6);
  for (let x = -36; x <= 36; x += 4) {
    put("box", "#ad9984", x, .1, -12, .6, 3.4, 1.15);
    for (const s of [-1, 1]) put("box", "#ad9984", x + s * .68, 1.1, -12, .42, 2, 1, 0, -s * .85);
  }
  if (index === 1) {
    for (const x of [-11, -7, 7, 11]) {
      put("column", cream, x, 2.4, -8, .14, 7, .14);
      put("rock", dark, x, 5.9, -7.8, .32, .32, .32);
      for (let i = 0; i < 3; i++) {
        const a = i * 2 * Math.PI / 3 + x;
        put("box", cream, x - Math.sin(a), 5.9 + Math.cos(a), -7.8, .2, 1.94, .12, 0, a);
      }
    }
  } else if (index === 2) {
    for (const x of [-9, 9]) {
      for (const dx of [-.42, .42]) put("box", d.trim, x + dx, 2.7, -6, .22, 7.6, .4);
      for (let i = 0; i < 7; i++) put("box", d.trim, x, i + .05, -6, .13, 1.3, .19, 0, i % 2 ? .72 : -.72);
      put("box", d.trim, x, 6.6, -6, 6, .38, .52);
      put("box", dark, x - 2.5, 6.2, -6, .9, .6, .86);
      put("box", dark, x + 2.4, 5.45, -6, .05, 2.22, .05);
      put("box", "#bb5345", x + 2.4, 4, -6, 1.5, .76, .86);
    }
  }
  return parts;
}
