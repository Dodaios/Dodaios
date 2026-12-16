// Ink and engraved growth rings for the entrance. The world is rendered by UE.
const icons = {
  canopy:
    "M12 2C7 8 3 12 3 16c0 3 3 5.3 6 5.3M12 2c5 6 9 10 9 14 0 3-3 5.3-6 5.3M12 8c-3.1 3.5-5.3 6.1-5.3 8s1.3 2.4 2.6 2.8M12 8c3.1 3.5 5.3 6.1 5.3 8s-1.3 2.4-2.6 2.8M12 13v9",
  home: "M2.5 11 12 3l9.5 8M5.5 9v11h13V9M10 20v-6h4v6",
  down: "m6 9 6 6 6-6",
  up: "m6 15 6-6 6 6",
  prev: "m14.5 6-6 6 6 6",
  next: "m9 6 6 6-6 6",
  close: "m6 6 12 12M6 18 18 6",
  arrow: "M3 12h17M14 6l6 6-6 6",
  muted: "M3 9h4l5-4v14l-5-4H3ZM16 9l5 6m-5 0 5-6",
  sound: "M3 9h4l5-4v14l-5-4H3ZM16 8q3.5 4 0 8m2.8-11q6 7 0 14",
  sun: "M16.5 12a4.5 4.5 0 1 1-9 0 4.5 4.5 0 1 1 9 0ZM12 1.8v2.5M12 19.7v2.5M1.8 12h2.5m15.4 0h2.5M5 5l1.8 1.8M17.2 17.2 19 19M5 19l1.8-1.8M17.2 6.8 19 5",
  moon: "M18.5 17A9 9 0 0 1 8 3.5a9.1 9.1 0 1 0 12.5 12.4Z",
  controls:
    "M3 6h5M12 6h9M3 12h10M17 12h4M3 18h3M10 18h11M12 6a2 2 0 1 1-4 0 2 2 0 0 1 4 0ZM17 12a2 2 0 1 1-4 0 2 2 0 0 1 4 0ZM10 18a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z",
  photo: "M3 7H7L9 4.5H15L17 7H21V20H3ZM16 13.5A4 4 0 1 1 8 13.5A4 4 0 1 1 16 13.5Z",
  hide: "m3 3 18 18M10.5 5.6A10.7 10.7 0 0 1 22 12a18 18 0 0 1-3.5 4.3M6.7 6.9A14.3 14.3 0 0 0 2 12c3.5 6 9.5 8 15 5M9.6 9.6a3.4 3.4 0 0 0 4.8 4.8",
  show: "M2 12C7 3.2 17 3.2 22 12c-5 8.8-15 8.8-20 0ZM15.2 12a3.2 3.2 0 1 1-6.4 0 3.2 3.2 0 1 1 6.4 0Z",
  full: "M3 9V4h5M16 4h5v5M3 15v5h5m8 0h5v-5",
  shrink: "M8 3v5H3m13-5v5h5M3 16h5v5m8 0v-5h5",
  pause: "M7 5h2.8v14H7zM14.2 5H17v14h-2.8z",
  play: "M7 4 20 12 7 20Z",
  orbit:
    "M8.8 16.3C4.8 15.6 2 13.9 2 12c0-2.8 4.5-5 10-5s10 2.2 10 5c0 2.2-3.3 4.1-7.7 4.8m2.2-2.6-2.7 2.6 2.9 2.4M13 12a1 1 0 1 1-2 0 1 1 0 1 1 2 0Z",
  tour: "M3 5.5h12.5v13H3zM15.5 10 21 7v10l-5.5-3",
  desk: "M3 4h18v13H3zM9 21h6M12 17v4",
  team: "M9 3h6v5H9zM3 16h6v5H3zM15 16h6v5h-6zM12 8v4M6 16v-4h12v4",
  display: "M3.3 4.5h17.4v12.7H3.3zM8 20h8",
  face: "M4 8.5a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2ZM12 6V3M9 11v2m6-2v2M10.5 16h3M2 11v4m20-4v4",
  hands:
    "M2 6h20v12H2ZM5 9h.4M8 9h.4M11 9h.4M14 9h.4M17 9h1M5 12h1m2.5 0h.4m2.6 0h.4m2.6 0h.4m2.5 0H19M8.5 15h7",
  code: "M7.5 7 2 12l5.5 5M16.5 7 22 12l-5.5 5M14.3 4l-4.6 16",
  more: "M5 12a1 1 0 1 1-2 0 1 1 0 1 1 2 0Zm8 0a1 1 0 1 1-2 0 1 1 0 1 1 2 0Zm8 0a1 1 0 1 1-2 0 1 1 0 1 1 2 0Z",
  cube: "M12 2 21 7v10l-9 5-9-5V7ZM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5",
  upload: "M4 15v5h16v-5M12 16V3M6.8 8.2 12 3l5.2 5.2",
  download: "M4 16v4h16v-4M12 15V3m-5.2 6.8L12 15l5.2-5.2",
  world: "m2 6 6-3 8 3 6-3v15l-6 3-8-3-6 3ZM8 3v15m8-12v15",
  history: "M3 12a9 9 0 1 0 2.2-5.9L3 9m0-5v5h5m4-2v5l3 2",
  check: "m4 12 5 5L20 6",
  exit: "M10 4H4v16h6M9 12h12m-5-5 5 5-5 5",
  print: "M6 9V3h12v6M6 17H3V9h18v8h-3M6 14h12v7H6zM17.5 11.5h.3",
  image: "M3 4h18v16H3zM3 17l6-6 4 4 3-3 5 5M17 8a1.2 1.2 0 1 1-2.4 0 1.2 1.2 0 1 1 2.4 0Z",
  cells: "M3 20V4h18v16M3 7h18M10 7v4h4V7m-2 4v2M8 18v-2h8v2M2 20h20",
  trio: "M7 5h10v11H7zM4 6 1 7v8l3 1M20 6l3 1v8l-3 1M12 16v4m-3 0h6",
  files: "M3 6h7l2 2h9v12H3zM3 11h18",
  repeat: "m14 2 4 4-4 4M18 6H7a4 4 0 0 0-4 4v2m7 10-4-4 4-4m-4 4h11a4 4 0 0 0 4-4v-2",
  gallery: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
};
export function icon(name) {
  return (
    '<i data-icon="' +
    name +
    '"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="' +
    (icons[name] || icons.next) +
    '"/></svg></i>'
  );
}
export function paintIcons() {
  document.querySelectorAll("i[data-icon]").forEach((node) => {
    node.outerHTML = icon(node.dataset.icon);
  });
}
export function engrave(map) {
  const tree = document.getElementById("growth");
  let state = 2267;
  const rand = () => (state = (state * 1664525 + 1013904223) >>> 0) / 4294967296;
  const c = Math.cos,
    s = Math.sin,
    tau = Math.PI * 2;
  const ink = ["#d9b478", "#a0c9d2", "#eb9664", "#e5b07b"][map];
  const shade = ["#879782", "#83999e", "#ae8f85", "#c89569"][map];
  const lines = [
    '<defs><linearGradient id="oak" x1=".13" x2=".82" y1=".01" y2=".84"><stop offset="0" stop-color="' +
      shade +
      '" stop-opacity=".42"/><stop offset=".4" stop-color="' +
      ink +
      '"/><stop offset=".67" stop-color="#f8dcac"/><stop offset="1" stop-color="' +
      shade +
      '"/></linearGradient></defs><g stroke="url(#oak)" fill="none" stroke-linecap="round">',
  ];
  const n = 312,
    widths = Array.from({ length: 9 }, (_, j) => rand() * tau);
  function xy(a, t) {
    const lobes =
      0.042 * s(4 * a + widths[2] + t * 0.41) +
      0.039 * s(a * 3 + widths[1] - 0.6 * t) +
      0.024 * c(7 * a + 0.9 + t) +
      0.012 * c(17 * a + widths[6]) +
      0.007 * c(39 * a + 6 * t);
    const wave = 1.6 * s(13 * a + t * 7.9) + 1.2 * s(9 * a - t * 14) + 0.46 * s(88 * a - 4 * t);
    const ring = (t * 512 + wave * t) * (1 + lobes + 0.012 * s(a * 4 + t * 26));
    const dx = 23 * s(4 * t) - 7 * s(13 * t);
    const dy = 11 * c(t * 6) - 11;
    return [dx + ring * c(a), dy + ring * s(a)];
  }
  function path(a, b, t) {
    const count = Math.ceil((n * (b - a)) / tau);
    let d = "";
    for (let i = 0; i <= count; i++) {
      const [x, y] = xy(a + ((b - a) * i) / count, t);
      d += (i ? "L" : "M") + x.toFixed(1) + " " + y.toFixed(1);
    }
    return d;
  }
  let t = 0.021;
  for (let i = 0; t < 1.035; i++) {
    const d = path(0, tau, t);
    const v = 0.12 + 0.35 * rand() + 0.17 * Math.sin(i * 0.62) ** 2;
    const w = i % 8 ? 0.31 + rand() * 0.65 : 1.04;
    lines.push(
      '<path d="' + d + 'Z" stroke-width="' + w.toFixed(2) + '" opacity="' + v.toFixed(2) + '"/>',
    );
    if (i % 3 === 0)
      lines.push('<path d="' + d + 'Z" stroke-width=".34" opacity=".53" transform="scale(1.004)"/>');
    if (i % 2 === 0) {
      const a = rand() * tau;
      lines.push('<path d="' + path(a, a + 0.6 + rand(), t) + '" stroke-width=".78" opacity=".68"/>');
    }
    t += 0.0049 + rand() * 0.006;
  }
  lines.push('</g><g stroke="' + ink + '" fill="none">');
  for (let i = 0; i < 195; i++) {
    const a = rand() * tau,
      t = 0.07 + rand() * 0.92;
    const x = xy(a, t),
      y = xy(a + 0.002, t + rand() * 0.1);
    lines.push('<path opacity=".34" stroke-width=".27" d="M' + x.join(" ") + "L" + y.join(" ") + '"/>');
  }
  for (const [a, t] of [
    [2.28, 0.525],
    [-2.13, 0.53],
    [0.85, 0.267],
    [-0.44, 0.184],
    [3.6, 0.393],
  ]) {
    const x = xy(a, t);
    lines.push(
      '<circle cx="' +
        x[0] +
        '" cy="' +
        x[1] +
        '" r="2" fill="' +
        ink +
        '"/><circle cx="' +
        x[0] +
        '" cy="' +
        x[1] +
        '" r="5.6" stroke-width=".48"/>',
    );
  }
  lines.push("</g>");
  tree.innerHTML = lines.join("");
}
