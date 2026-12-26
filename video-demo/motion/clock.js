/* Deterministic 60fps Video Clock & Animation Primitives for Playwright->FFmpeg capture.
 *
 * Every motion scene or overlay registers a pure render callback:
 *   window.registerScene((t, duration, config) => stateHashOrNull)
 *
 * The renderer drives exact frames via:
 *   window.setVideoTime(frame / 60.0, durationSeconds)
 * guaranteeing 0.000ms jitter and zero dropped frames on any CPU speed.
 */
(function () {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";

  function clamp01(v) {
    return v <= 0 ? 0 : v >= 1 ? 1 : v;
  }

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  function remap(t, t0, t1) {
    if (t1 <= t0) return t >= t0 ? 1 : 0;
    return clamp01((t - t0) / (t1 - t0));
  }

  /* Exact cubic-bezier evaluator matching CSS cubic-bezier(x1, y1, x2, y2). */
  function cubicBezier(x1, y1, x2, y2) {
    function sampleX(u) {
      return ((3 * (1 - u) * (1 - u) * x1 + 3 * (1 - u) * u * x2) + u * u) * u;
    }
    function sampleY(u) {
      return ((3 * (1 - u) * (1 - u) * y1 + 3 * (1 - u) * u * y2) + u * u) * u;
    }
    function sampleDX(u) {
      return 3 * (1 - u) * (1 - u) * x1 + 6 * (1 - u) * u * (x2 - x1) + 3 * u * u * (1 - x2);
    }
    return function (x) {
      if (x <= 0) return 0;
      if (x >= 1) return 1;
      let u = x;
      for (let i = 0; i < 6; i++) {
        const dx = sampleX(u) - x;
        const d = sampleDX(u);
        if (Math.abs(dx) < 1e-6) break;
        if (Math.abs(d) < 1e-6) break;
        u = clamp01(u - dx / d);
      }
      return sampleY(u);
    };
  }

  function easeOutCubic(x) {
    const t = clamp01(x);
    return 1 - Math.pow(1 - t, 3);
  }

  function easeInOutCubic(x) {
    const t = clamp01(x);
    return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
  }

  function easeOutBack(x) {
    const t = clamp01(x);
    const c1 = 1.70158;
    const c3 = c1 + 1;
    return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2);
  }

  function easeOutExpo(x) {
    const t = clamp01(x);
    return t >= 1 ? 1 : 1 - Math.pow(2, -10 * t);
  }

  const EASE_SMOOTH = cubicBezier(0.22, 1, 0.36, 1);
  const EASE_HIGHLIGHT = cubicBezier(0.16, 1, 0.3, 1);

  /* Realistic typing slicer: returns prefix of fullText visible at time t. */
  function typedSlice(fullText, t, startT, endT) {
    if (t <= startT) return "";
    if (t >= endT) return fullText;
    const n = fullText.length;
    if (n === 0) return "";
    const p = clamp01((t - startT) / Math.max(0.001, endT - startT));
    const count = Math.min(n, Math.floor(p * n + 0.0001));
    return fullText.slice(0, count);
  }

  /* Deterministic 2Hz terminal caret blink (solid during typing). */
  function caretVisible(t, isTyping) {
    if (isTyping) return true;
    return Math.floor(t * 2.0) % 2 === 0;
  }

  /* Borderless flat marker sweep via clip-path:
   * Default 233ms (14 frames @ 60fps) L->R wipe, hold, 200ms fade out.
   */
  function applyHighlightBar(el, t, startT, holdDur, sweepDur, fadeDur) {
    if (!el) return "off";
    const sDur = sweepDur != null ? sweepDur : 0.233;
    const hDur = holdDur != null ? holdDur : 1.8;
    const fDur = fadeDur != null ? fadeDur : 0.2;
    const endHold = startT + sDur + hDur;
    const endAll = endHold + fDur;

    if (t < startT || t >= endAll) {
      el.style.opacity = "0";
      el.style.clipPath = "inset(0 100% 0 0)";
      return "off";
    }
    if (t < startT + sDur) {
      const p = EASE_HIGHLIGHT((t - startT) / sDur);
      const rightPct = ((1 - p) * 100).toFixed(2);
      el.style.opacity = "1";
      el.style.clipPath = "inset(0 " + rightPct + "% 0 0)";
      return "sw:" + rightPct;
    }
    if (t < endHold) {
      el.style.opacity = "1";
      el.style.clipPath = "inset(0 0% 0 0)";
      return "hold";
    }
    const fp = clamp01((t - endHold) / fDur);
    const op = (1 - fp).toFixed(3);
    el.style.opacity = op;
    el.style.clipPath = "inset(0 0% 0 0)";
    return "fade:" + op;
  }

  function _createSvgIcon(kind) {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", kind === "play" ? "32" : "34");
    svg.setAttribute("height", kind === "play" ? "32" : "34");
    svg.setAttribute("fill", "currentColor");
    svg.setAttribute("aria-hidden", "true");
    svg.style.display = "block";

    if (kind === "play") {
      const poly = document.createElementNS(SVG_NS, "polygon");
      poly.setAttribute("points", "6,4 21,12 6,20");
      svg.appendChild(poly);
    } else {
      const p1 = document.createElementNS(SVG_NS, "polygon");
      p1.setAttribute("points", "2,4 12,12 2,20");
      const p2 = document.createElementNS(SVG_NS, "polygon");
      p2.setAttribute("points", "12,4 22,12 12,20");
      svg.appendChild(p1);
      svg.appendChild(p2);
    }
    return svg;
  }

  function _setGlyphMode(glyphEl, mode) {
    if (!glyphEl) return;
    if (glyphEl.dataset.iconMode === mode) return;
    glyphEl.dataset.iconMode = mode;
    glyphEl.replaceChildren(_createSvgIcon(mode));
  }

  /* High-contrast off-white SpeedBadge lifecycle:
   * - 250ms (15 frames @ 60fps) clean ease-out entry
   * - holds fastLabel (e.g. "x3" / "x8") with double-triangle FF glyph
   * - at flipT flips crisply to plain #0A0A0A play triangle (NO "1x" text, NO green rim) for 650ms
   * - exits smoothly over 220ms
   */
  function applySpeedBadge(el, glyphEl, textEl, t, opts) {
    if (!el) return "off";
    const startT = opts.startT;
    const flipT = opts.flipT;
    const fastLabel = opts.fastLabel || "x3";
    const inDur = opts.inDur != null ? opts.inDur : 0.25;
    const flipHold = opts.flipHold != null ? opts.flipHold : 0.65;
    const outDur = opts.outDur != null ? opts.outDur : 0.22;
    const endT = flipT + flipHold + outDur;

    if (t < startT || t >= endT) {
      el.style.opacity = "0";
      el.style.transform = "translate3d(0, 14px, 0) scale(0.94)";
      return "off";
    }

    if (t < startT + inDur) {
      const p = EASE_SMOOTH((t - startT) / inDur);
      const dy = lerp(14, 0, p).toFixed(2);
      const sc = lerp(0.94, 1.0, p).toFixed(4);
      const op = clamp01((t - startT) / (inDur * 0.65)).toFixed(3);
      _setGlyphMode(glyphEl, "ff");
      if (textEl) textEl.textContent = fastLabel;
      el.style.opacity = op;
      el.style.transform = "translate3d(0, " + dy + "px, 0) scale(" + sc + ")";
      return "in:" + sc;
    }

    if (t < flipT) {
      _setGlyphMode(glyphEl, "ff");
      if (textEl) textEl.textContent = fastLabel;
      el.style.opacity = "1";
      el.style.transform = "translate3d(0, 0, 0) scale(1)";
      return "fast:" + fastLabel;
    }

    if (t < flipT + flipHold) {
      _setGlyphMode(glyphEl, "play");
      if (textEl) textEl.textContent = "";
      el.style.opacity = "1";
      el.style.transform = "translate3d(0, 0, 0) scale(1)";
      return "play";
    }

    const fp = clamp01((t - (flipT + flipHold)) / outDur);
    const op = (1 - fp).toFixed(3);
    const dy = lerp(0, 10, EASE_SMOOTH(fp)).toFixed(2);
    _setGlyphMode(glyphEl, "play");
    if (textEl) textEl.textContent = "";
    el.style.opacity = op;
    el.style.transform = "translate3d(0, " + dy + "px, 0) scale(0.97)";
    return "out:" + op;
  }

  /* Parse query string parameters for standalone inspection / template modes. */
  function parseQueryParams() {
    const params = new URLSearchParams(window.location.search);
    const out = {};
    params.forEach(function (v, k) {
      out[k] = v;
    });
    return out;
  }

  let _renderFn = null;
  let _config = parseQueryParams();
  let _lastT = 0;
  let _lastDur = 10;

  window.registerScene = function (renderFn) {
    _renderFn = renderFn;
  };

  window.setSceneConfig = function (cfg) {
    _config = Object.assign({}, _config, cfg || {});
    if (_config.transparent === "1" || _config.transparent === true) {
      document.documentElement.classList.add("overlay-transparent");
      document.body.classList.add("overlay-transparent");
    }
    if (typeof _renderFn === "function") {
      return _renderFn(_lastT, _lastDur, _config);
    }
    return null;
  };

  window.getSceneConfig = function () {
    return _config;
  };

  window.setVideoTime = function (tSeconds, durationSeconds, params) {
    _lastT = Number(tSeconds) || 0;
    _lastDur = Number(durationSeconds) || _lastDur || 10;
    if (params && typeof params === "object") {
      _config = Object.assign({}, _config, params);
      if (_config.transparent === "1" || _config.transparent === true) {
        document.documentElement.classList.add("overlay-transparent");
        document.body.classList.add("overlay-transparent");
      }
    }
    if (typeof _renderFn === "function") {
      return _renderFn(_lastT, _lastDur, _config);
    }
    return null;
  };

  /* Fast exact dual-32-bit FNV/Murmur fingerprint of all visible DOM/SVG state.
   * Motion templates are pure DOM/SVG mutations with zero canvas or CSS keyframes,
   * so identical DOM snapshots render bit-for-bit identical video frames.
   */
  function domVisualHash() {
    const docEl = document.documentElement;
    const body = document.body;
    const snap =
      (docEl ? docEl.className : "") +
      "|" +
      (docEl ? docEl.getAttribute("style") || "" : "") +
      "|" +
      (body ? body.className : "") +
      "|" +
      (body ? body.getAttribute("style") || "" : "") +
      "|" +
      (body ? body.innerHTML : "");
    let h1 = 0x811c9dc5;
    let h2 = 0x9e3779b1;
    for (let i = 0; i < snap.length; i++) {
      const c = snap.charCodeAt(i);
      h1 = Math.imul(h1 ^ c, 16777619);
      h2 = Math.imul(h2 ^ c, 2246822519);
    }
    return (h1 >>> 0).toString(16) + ":" + (h2 >>> 0).toString(16) + ":" + snap.length;
  }

  /* Step frame-by-frame in V8 until the DOM visual hash changes from prevHash. */
  window.advanceUntilDomChange = function (
    startFrame,
    totalFrames,
    fps,
    durationSeconds,
    prevHash,
    frameStep
  ) {
    let repeated = 0;
    let f = startFrame;
    const safeFps = Number(fps) || 60;
    const step = Math.max(1, Math.floor(Number(frameStep) || 1));
    while (f < totalFrames) {
      window.setVideoTime(f / safeFps, durationSeconds);
      const h = domVisualHash();
      const emitCount = Math.min(step, totalFrames - f);
      if (prevHash !== null && h === prevHash) {
        repeated += emitCount;
        f += emitCount;
      } else {
        return { frame: f, emit: emitCount, repeated: repeated, hash: h, done: false };
      }
    }
    return { frame: f, emit: 0, repeated: repeated, hash: prevHash, done: true };
  };

  window.MotionClock = {
    clamp01: clamp01,
    lerp: lerp,
    remap: remap,
    cubicBezier: cubicBezier,
    easeOutCubic: easeOutCubic,
    easeInOutCubic: easeInOutCubic,
    easeOutBack: easeOutBack,
    easeOutExpo: easeOutExpo,
    EASE_SMOOTH: EASE_SMOOTH,
    EASE_HIGHLIGHT: EASE_HIGHLIGHT,
    typedSlice: typedSlice,
    caretVisible: caretVisible,
    applyHighlightBar: applyHighlightBar,
    applySpeedBadge: applySpeedBadge,
    parseQueryParams: parseQueryParams,
    domVisualHash: domVisualHash,
  };

  function bootstrap() {
    if (window.DodaiosBrand && typeof window.DodaiosBrand.mountAllLogos === "function") {
      window.DodaiosBrand.mountAllLogos();
    }
    if (_config.transparent === "1") {
      document.documentElement.classList.add("overlay-transparent");
      document.body.classList.add("overlay-transparent");
    }
    const initT = _config.t != null ? Number(_config.t) : 0;
    const initDur = _config.dur != null ? Number(_config.dur) : 10;
    if (typeof _renderFn === "function") {
      window.setVideoTime(initT, initDur);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bootstrap);
  } else {
    bootstrap();
  }
})();
