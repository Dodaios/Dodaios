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
