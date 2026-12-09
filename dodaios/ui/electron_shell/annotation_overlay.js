"use strict";

/**
 * Self-contained Shadow-DOM visual annotation overlay injected into a live
 * Chromium `WebContentsView` tab.
 *
 * Uses direct CSSOM property assignment (`Object.assign(el.style, ...)`)
 * instead of `<style>` tags so strict `style-src` Content-Security-Policies
 * (such as github.com) can never strip the overlay's layout or pointer events.
 */

const DEFAULT_LABELS = {
  placeholder: "Describe what to change here...",
  save: "Save",
  cancel: "Cancel",
  delete: "Delete",
  regionLabel: "Region",
  hint: "Click an element or drag a box to comment · Esc to exit",
};

function buildAnnotationOverlayScript({
  channelPrefix,
  initialAnnotations = [],
  active = true,
  labels = {},
} = {}) {
  if (typeof channelPrefix !== "string" || !channelPrefix) {
    throw new Error("channelPrefix is required");
  }
  const mergedLabels = { ...DEFAULT_LABELS, ...(labels && typeof labels === "object" ? labels : {}) };
  const payload = JSON.stringify({
    channelPrefix,
    initialAnnotations: Array.isArray(initialAnnotations) ? initialAnnotations : [],
    active: Boolean(active),
    labels: mergedLabels,
  });

  return `(() => {
    const CFG = ${payload};
    const KEY = CFG.channelPrefix;
    const HOST_ID = "__dodaios_annot_host__";

    if (window[KEY] && typeof window[KEY].setActive === "function") {
      window[KEY].updateLabels(CFG.labels);
      window[KEY].syncAnnotations(CFG.initialAnnotations);
      window[KEY].setActive(CFG.active);
      return true;
    }

    const stale = document.getElementById(HOST_ID);
    if (stale) stale.remove();

    let isActive = Boolean(CFG.active);
    let captureMode = false;
    let labels = CFG.labels;
    let annotations = Array.isArray(CFG.initialAnnotations) ? CFG.initialAnnotations.slice() : [];
    const liveElements = new Map();

    let pointerDown = false;
    let isDragging = false;
    let startX = 0;
    let startY = 0;
    let downElement = null;
    let hoveredElement = null;
    let draft = null;
    let rafId = 0;

    function setStyle(el, styles) {
      for (const [prop, val] of Object.entries(styles)) {
        el.style[prop] = val;
      }
      return el;
    }

    function emit(type, data) {
      try {
        console.debug(KEY + JSON.stringify({ type, ...data }));
      } catch {
        // Ignore serialization failures on exotic pages.
      }
    }

    function escapeCssIdent(str) {
      if (typeof CSS !== "undefined" && typeof CSS.escape === "function") {
        return CSS.escape(str);
      }
      return String(str).replace(/[^a-zA-Z0-9_-]/g, "\\\\$&");
    }

    function cleanClassList(el) {
      if (!el || !el.classList) return [];
      return Array.from(el.classList)
        .filter((c) => c && c.length <= 48 && !/^(__|css-|sc-)/.test(c))
        .slice(0, 6);
    }

    function buildUniqueSelector(el) {
      if (!el || el.nodeType !== 1) return "";
      if (el.id) {
        const byId = "#" + escapeCssIdent(el.id);
        try {
          if (document.querySelectorAll(byId).length === 1) return byId;
        } catch {}
      }
      const testId = el.getAttribute && el.getAttribute("data-testid");
      if (testId) {
        const byTestId = '[data-testid="' + String(testId).replace(/"/g, '\\\\"') + '"]';
        try {
          if (document.querySelectorAll(byTestId).length === 1) return byTestId;
        } catch {}
      }
      const parts = [];
      let cur = el;
      let depth = 0;
      while (cur && cur.nodeType === 1 && cur !== document.documentElement && depth < 6) {
        let seg = cur.tagName.toLowerCase();
        if (cur.id) {
          seg = "#" + escapeCssIdent(cur.id);
          parts.unshift(seg);
          break;
        }
        const cls = cleanClassList(cur).slice(0, 2);
        if (cls.length) {
          seg += "." + cls.map(escapeCssIdent).join(".");
        }
        const parent = cur.parentElement;
        if (parent) {
          const sameTag = Array.from(parent.children).filter((c) => c.tagName === cur.tagName);
          if (sameTag.length > 1) {
            seg += ":nth-of-type(" + (sameTag.indexOf(cur) + 1) + ")";
          }
        }
        parts.unshift(seg);
        const candidate = parts.join(" > ");
        try {
          if (document.querySelectorAll(candidate).length === 1) return candidate;
        } catch {}
        cur = parent;
        depth += 1;
      }
      return parts.join(" > ");
    }

    function extractReactInfo(el) {
      try {
        let cur = el;
        let fiber = null;
        let hops = 0;
        while (cur && hops < 4) {
          const key = Object.keys(cur).find(
            (k) => k.startsWith("__reactFiber$") || k.startsWith("__reactInternalInstance$"),
          );
          if (key && cur[key]) {
            fiber = cur[key];
            break;
          }
          cur = cur.parentElement;
          hops += 1;
        }
        if (!fiber) return { reactComponent: "", sourceHint: "" };
        const names = [];
        let sourceHint = "";
        let node = fiber;
        let steps = 0;
        while (node && steps < 30 && names.length < 3) {
          const type = node.type;
          if (typeof type === "function" || (typeof type === "object" && type !== null)) {
            const name =
              type.displayName ||
              type.name ||
              (type.render && (type.render.displayName || type.render.name)) ||
              (type.type && (type.type.displayName || type.type.name)) ||
              "";
            if (name && /^[A-Z]/.test(name) && !names.includes(name)) {
              names.unshift(name);
            }
          }
          if (!sourceHint && node._debugSource && node._debugSource.fileName) {
            const file = String(node._debugSource.fileName);
            const line = node._debugSource.lineNumber ? ":" + node._debugSource.lineNumber : "";
            sourceHint = file + line;
          }
          node = node.return;
          steps += 1;
        }
        return { reactComponent: names.join(" > "), sourceHint };
      } catch {
        return { reactComponent: "", sourceHint: "" };
      }
    }

    function extractElementInfo(el) {
      if (!el || el.nodeType !== 1) return null;
      const tagName = el.tagName.toLowerCase();
      const id = el.id ? String(el.id).slice(0, 80) : "";
      const className = cleanClassList(el).join(" ");
      const selector = buildUniqueSelector(el);
      const dataTestId = (el.getAttribute && el.getAttribute("data-testid")) || "";
      const ariaLabel = (el.getAttribute && el.getAttribute("aria-label")) || "";
      const role = (el.getAttribute && el.getAttribute("role")) || "";
      const rawText = (el.innerText || el.textContent || "").replace(/\\s+/g, " ").trim();
      const text = rawText.slice(0, 180);
      const { reactComponent, sourceHint } = extractReactInfo(el);

      let styles = {};
      try {
        const cs = window.getComputedStyle(el);
        styles = {
          display: cs.display,
          color: cs.color,
          backgroundColor: cs.backgroundColor,
          fontSize: cs.fontSize,
          fontWeight: cs.fontWeight,
          padding: cs.padding,
          margin: cs.margin,
          borderRadius: cs.borderRadius,
        };
      } catch {}

      let outerHtmlSnippet = "";
      try {
        const clone = el.cloneNode(false);
        outerHtmlSnippet = String(clone.outerHTML || "").slice(0, 260);
      } catch {}

      return {
        tagName,
        ...(id ? { id } : {}),
        ...(className ? { className } : {}),
        selector,
        ...(dataTestId ? { dataTestId } : {}),
        ...(ariaLabel ? { ariaLabel } : {}),
        ...(role ? { role } : {}),
        ...(text ? { text } : {}),
        ...(reactComponent ? { reactComponent } : {}),
        ...(sourceHint ? { sourceHint } : {}),
        ...(outerHtmlSnippet ? { outerHtmlSnippet } : {}),
        styles,
      };
    }

    function elementsInsideRect(rect) {
      const results = [];
      const seen = new Set();
      const candidates = document.querySelectorAll(
        "button, a, input, textarea, select, h1, h2, h3, h4, img, [role='button'], [data-testid], p, li, label",
      );
      for (const el of candidates) {
        if (results.length >= 6) break;
        if (el.id === HOST_ID || el.closest("#" + HOST_ID)) continue;
        const r = el.getBoundingClientRect();
        if (r.width < 4 || r.height < 4) continue;
        const overlaps =
          r.left < rect.x + rect.width &&
          r.right > rect.x &&
          r.top < rect.y + rect.height &&
          r.bottom > rect.y;
        if (!overlaps) continue;
        const info = extractElementInfo(el);
        if (info && info.selector && !seen.has(info.selector)) {
          seen.add(info.selector);
          results.push(info);
        }
      }
      return results;
    }

    function viewportSnapshot() {
      return {
        width: window.innerWidth || 0,
        height: window.innerHeight || 0,
        scrollX: Math.round(window.scrollX || 0),
        scrollY: Math.round(window.scrollY || 0),
        dpr: Number(window.devicePixelRatio || 1),
      };
    }

    function roundRect(r) {
      return {
        x: Math.round(r.x),
        y: Math.round(r.y),
        width: Math.max(1, Math.round(r.width)),
        height: Math.max(1, Math.round(r.height)),
      };
    }

    function toPageRect(r) {
      return {
        x: Math.round(r.x + (window.scrollX || 0)),
        y: Math.round(r.y + (window.scrollY || 0)),
        width: Math.max(1, Math.round(r.width)),
        height: Math.max(1, Math.round(r.height)),
      };
    }

    function shortTargetLabel(info, rect) {
      if (!info) return labels.regionLabel + " " + Math.round(rect.width) + "×" + Math.round(rect.height);
      if (info.reactComponent) {
        const tail = info.reactComponent.split(" > ").pop();
        return tail + " <" + info.tagName + ">";
      }
      if (info.dataTestId) return "<" + info.tagName + ' data-testid="' + info.dataTestId + '">';
      if (info.id) return "<" + info.tagName + "#" + info.id + ">";
      if (info.className) {
        const first = info.className.split(" ")[0];
        return "<" + info.tagName + "." + first + ">";
      }
      return "<" + info.tagName + ">";
    }

    const FONT_SANS = '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif';
    const FONT_MONO = 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';

    // --- Mount Shadow DOM host (100% CSP-safe CSSOM styles) ---
    const host = setStyle(document.createElement("div"), {
      position: "fixed",
      inset: "0",
      zIndex: "2147483647",
      pointerEvents: "none",
      margin: "0",
      padding: "0",
      border: "0",
      background: "transparent",
    });
    host.id = HOST_ID;
    const shadow = host.attachShadow({ mode: "open" });

    const shield = setStyle(document.createElement("div"), {
      position: "fixed",
      inset: "0",
      pointerEvents: "none",
      cursor: "crosshair",
      background: "transparent",
    });
    const pinsLayer = setStyle(document.createElement("div"), {
      position: "fixed",
      inset: "0",
      pointerEvents: "none",
    });
    const hoverBox = setStyle(document.createElement("div"), {
      position: "fixed",
      pointerEvents: "none",
      display: "none",
      boxSizing: "border-box",
      border: "2px solid #3b82f6",
      background: "rgba(59, 130, 246, 0.14)",
      borderRadius: "4px",
    });
    const hoverTag = setStyle(document.createElement("div"), {
      position: "fixed",
      pointerEvents: "none",
      display: "none",
      boxSizing: "border-box",
      background: "#0f172a",
      color: "#f8fafc",
      fontSize: "11px",
      lineHeight: "1.3",
      padding: "3px 7px",
      borderRadius: "5px",
      fontFamily: FONT_MONO,
      boxShadow: "0 4px 12px rgba(0, 0, 0, 0.28)",
      whiteSpace: "nowrap",
      maxWidth: "320px",
      overflow: "hidden",
      textOverflow: "ellipsis",
    });
    const dragBox = setStyle(document.createElement("div"), {
      position: "fixed",
      pointerEvents: "none",
      display: "none",
      boxSizing: "border-box",
      border: "2px dashed #f59e0b",
      background: "rgba(245, 158, 11, 0.14)",
      borderRadius: "4px",
    });
    const hintPill = setStyle(document.createElement("div"), {
      position: "fixed",
      bottom: "14px",
      left: "50%",
      transform: "translateX(-50%)",
      background: "rgba(15, 23, 42, 0.92)",
      color: "#f8fafc",
      border: "1px solid rgba(148, 163, 184, 0.35)",
      borderRadius: "999px",
      padding: "6px 14px",
      fontSize: "12px",
      fontWeight: "500",
      fontFamily: FONT_SANS,
      boxShadow: "0 8px 24px rgba(0, 0, 0, 0.32)",
      pointerEvents: "none",
      whiteSpace: "nowrap",
      maxWidth: "calc(100vw - 24px)",
      overflow: "hidden",
      textOverflow: "ellipsis",
      display: "none",
    });
    hintPill.textContent = labels.hint;

    const popover = setStyle(document.createElement("div"), {
      position: "fixed",
      pointerEvents: "auto",
      display: "none",
      boxSizing: "border-box",
      width: "310px",
      maxWidth: "calc(100vw - 20px)",
      background: "#111827",
      color: "#f9fafb",
      border: "1px solid rgba(148, 163, 184, 0.35)",
      borderRadius: "12px",
      padding: "10px",
      fontFamily: FONT_SANS,
      boxShadow: "0 16px 40px rgba(0, 0, 0, 0.48)",
    });
    const popHead = setStyle(document.createElement("div"), {
      display: "flex",
      alignItems: "center",
      gap: "6px",
      marginBottom: "8px",
      fontSize: "11px",
      color: "#cbd5e1",
    });
    const popNum = setStyle(document.createElement("span"), {
      display: "inline-flex",
      alignItems: "center",
      justifyContent: "center",
      minWidth: "20px",
      height: "20px",
      padding: "0 5px",
      borderRadius: "999px",
      background: "#f59e0b",
      color: "#0f172a",
      fontWeight: "700",
      fontSize: "11px",
    });
    const popTarget = setStyle(document.createElement("span"), {
      flex: "1",
      minWidth: "0",
      overflow: "hidden",
      textOverflow: "ellipsis",
      whiteSpace: "nowrap",
      fontFamily: FONT_MONO,
    });
    popHead.append(popNum, popTarget);

    const popInput = setStyle(document.createElement("textarea"), {
      width: "100%",
      boxSizing: "border-box",
      minHeight: "66px",
      maxHeight: "160px",
      resize: "vertical",
      borderRadius: "8px",
      border: "1px solid rgba(148, 163, 184, 0.35)",
      background: "#0b1120",
      color: "#f8fafc",
      padding: "8px",
      fontSize: "13px",
      lineHeight: "1.4",
      outline: "none",
      fontFamily: FONT_SANS,
    });
    popInput.placeholder = labels.placeholder;

    const popActions = setStyle(document.createElement("div"), {
      display: "flex",
      alignItems: "center",
      justifyContent: "flex-end",
      gap: "6px",
      marginTop: "8px",
    });
    function makeBtn(bg, color, text, extra = {}) {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = text;
      return setStyle(b, {
        border: "0",
        borderRadius: "7px",
        padding: "5px 10px",
        fontSize: "12px",
        fontWeight: "500",
        cursor: "pointer",
        fontFamily: FONT_SANS,
        background: bg,
        color,
        ...extra,
      });
    }
    const btnDelete = makeBtn("rgba(239, 68, 68, 0.18)", "#fca5a5", labels.delete, { marginRight: "auto" });
    const btnCancel = makeBtn("transparent", "#cbd5e1", labels.cancel);
    const btnSave = makeBtn("#3b82f6", "#ffffff", labels.save);
    popActions.append(btnDelete, btnCancel, btnSave);
    popover.append(popHead, popInput, popActions);

    shadow.append(shield, pinsLayer, hoverBox, hoverTag, dragBox, hintPill, popover);
    (document.body || document.documentElement).appendChild(host);

    function elementAt(x, y) {
      const prev = shield.style.pointerEvents;
      shield.style.pointerEvents = "none";
      const prevHost = host.style.display;
      host.style.display = "none";
      let el = null;
      try {
        el = document.elementFromPoint(x, y);
      } catch {
        el = null;
      }
      host.style.display = prevHost;
      shield.style.pointerEvents = prev;
      return el;
    }

    function resolveRectForAnnotation(item) {
      if (item.kind === "element") {
        let el = liveElements.get(item.id) || null;
        if ((!el || !el.isConnected) && item.element && item.element.selector) {
          try {
            el = document.querySelector(item.element.selector);
            if (el) liveElements.set(item.id, el);
          } catch {}
        }
        if (el && el.isConnected) {
          const r = el.getBoundingClientRect();
          if (r.width > 0 && r.height > 0) {
            return { x: r.left, y: r.top, width: r.width, height: r.height };
          }
        }
      }
      const pr = item.pageRect || item.rect;
      return {
        x: pr.x - (window.scrollX || 0),
        y: pr.y - (window.scrollY || 0),
        width: pr.width,
        height: pr.height,
      };
    }

    function renderPins(pulseId) {
      pinsLayer.textContent = "";
      const currentUrl = window.location.href;
      const visible = annotations.filter((a) => !a.url || a.url === currentUrl);
      if (visible.length === 0) return;

      for (const item of visible) {
        const r = resolveRectForAnnotation(item);
        const box = setStyle(document.createElement("div"), {
          position: "fixed",
          pointerEvents: "none",
          boxSizing: "border-box",
          border: "2px solid #f59e0b",
          background: "rgba(245, 158, 11, 0.12)",
          borderRadius: "4px",
          left: r.x + "px",
          top: r.y + "px",
          width: Math.max(8, r.width) + "px",
          height: Math.max(8, r.height) + "px",
          boxShadow: pulseId === item.id ? "0 0 0 4px rgba(245, 158, 11, 0.45)" : "none",
        });

        const badge = setStyle(document.createElement("button"), {
          position: "fixed",
          pointerEvents: "auto",
          cursor: "pointer",
          boxSizing: "border-box",
          minWidth: "24px",
          height: "24px",
          padding: "0 6px",
          borderRadius: "999px",
          border: "2px solid #ffffff",
          background: "#f59e0b",
          color: "#0f172a",
          fontSize: "12px",
          fontWeight: "700",
          fontFamily: FONT_SANS,
          lineHeight: "20px",
          textAlign: "center",
          boxShadow: "0 3px 10px rgba(0, 0, 0, 0.35)",
          transform: "translate(-50%, -50%)",
          left: Math.max(14, Math.min(window.innerWidth - 14, r.x)) + "px",
          top: Math.max(14, Math.min(window.innerHeight - 14, r.y)) + "px",
        });
        badge.type = "button";
        badge.textContent = String(item.number);
        badge.title = "#" + item.number + ": " + (item.comment || "");
        badge.addEventListener("pointerdown", (e) => e.stopPropagation());
        badge.addEventListener("click", (e) => {
          e.preventDefault();
          e.stopPropagation();
          openPopoverForEdit(item, r);
        });
        pinsLayer.append(box, badge);
      }
    }

    function scheduleRenderPins() {
      if (rafId) return;
      rafId = window.requestAnimationFrame(() => {
        rafId = 0;
        renderPins();
      });
    }

    function hideHover() {
      hoverBox.style.display = "none";
      hoverTag.style.display = "none";
      hoveredElement = null;
    }

    function placePopover(anchorRect) {
      const popW = 310;
      const popH = 155;
      const margin = 10;
      let left = anchorRect.x;
      let top = anchorRect.y + anchorRect.height + 10;
      if (top + popH > window.innerHeight - margin) {
        top = Math.max(margin, anchorRect.y - popH - 10);
      }
      if (left + popW > window.innerWidth - margin) {
        left = Math.max(margin, window.innerWidth - popW - margin);
      }
      left = Math.max(margin, left);
      popover.style.left = left + "px";
      popover.style.top = top + "px";
    }

    function closePopover() {
      draft = null;
      popover.style.display = "none";
      dragBox.style.display = "none";
    }

    function openPopoverForNew(nextDraft) {
      draft = nextDraft;
      const nextNum = annotations.length + 1;
      popNum.textContent = "#" + nextNum;
      popTarget.textContent = shortTargetLabel(nextDraft.element, nextDraft.rect);
      popInput.placeholder = labels.placeholder;
      popInput.value = "";
      btnDelete.style.display = "none";
      popover.style.display = "block";
      placePopover(nextDraft.rect);
      hideHover();
      dragBox.style.display = "block";
      dragBox.style.left = nextDraft.rect.x + "px";
      dragBox.style.top = nextDraft.rect.y + "px";
      dragBox.style.width = nextDraft.rect.width + "px";
      dragBox.style.height = nextDraft.rect.height + "px";
      window.setTimeout(() => popInput.focus(), 0);
    }

    function openPopoverForEdit(item, currentRect) {
      draft = {
        mode: "edit",
        annotationId: item.id,
        kind: item.kind,
        rect: currentRect,
        pageRect: item.pageRect,
        element: item.element,
        regionElements: item.regionElements,
      };
      popNum.textContent = "#" + item.number;
      popTarget.textContent = shortTargetLabel(item.element, currentRect);
      popInput.placeholder = labels.placeholder;
      popInput.value = item.comment || "";
      btnDelete.style.display = "inline-block";
      popover.style.display = "block";
      placePopover(currentRect);
      hideHover();
      window.setTimeout(() => {
        popInput.focus();
        popInput.select();
      }, 0);
    }

    function commitDraft() {
      if (!draft) return;
      const comment = popInput.value.trim();
      if (!comment) {
        popInput.focus();
        return;
      }
      if (draft.mode === "edit" && draft.annotationId) {
        annotations = annotations.map((a) =>
          a.id === draft.annotationId ? { ...a, comment } : a,
        );
        emit("update", { annotations });
      } else {
        const id = "ann_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2, 7);
        const item = {
          id,
          number: annotations.length + 1,
          kind: draft.kind,
          url: window.location.href,
          pageTitle: document.title || "",
          comment,
          rect: roundRect(draft.rect),
          pageRect: roundRect(draft.pageRect),
          viewport: viewportSnapshot(),
          ...(draft.element ? { element: draft.element } : {}),
          ...(draft.regionElements && draft.regionElements.length ? { regionElements: draft.regionElements } : {}),
          createdAt: Date.now(),
        };
        if (draft.liveEl) liveElements.set(id, draft.liveEl);
        annotations = [...annotations, item];
        emit("update", { annotations });
      }
      closePopover();
      renderPins();
    }

    function deleteDraft() {
      if (!draft || draft.mode !== "edit" || !draft.annotationId) return;
      liveElements.delete(draft.annotationId);
      annotations = annotations
        .filter((a) => a.id !== draft.annotationId)
        .map((a, idx) => ({ ...a, number: idx + 1 }));
      emit("update", { annotations });
      closePopover();
      renderPins();
    }

    for (const ev of ["keydown", "keyup", "keypress", "mousedown", "pointerdown", "click"]) {
      popover.addEventListener(ev, (e) => e.stopPropagation());
    }

    btnSave.addEventListener("click", commitDraft);
    btnCancel.addEventListener("click", closePopover);
    btnDelete.addEventListener("click", deleteDraft);
    popInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        commitDraft();
      } else if (e.key === "Escape") {
        e.preventDefault();
        closePopover();
      }
    });

    shield.addEventListener("pointermove", (e) => {
      if (!isActive || captureMode) return;
      if (pointerDown) {
        const dx = Math.abs(e.clientX - startX);
        const dy = Math.abs(e.clientY - startY);
        if (!isDragging && (dx >= 10 || dy >= 10)) {
          isDragging = true;
          hideHover();
        }
        if (isDragging) {
          const left = Math.min(startX, e.clientX);
          const top = Math.min(startY, e.clientY);
          const width = Math.abs(e.clientX - startX);
          const height = Math.abs(e.clientY - startY);
          dragBox.style.display = "block";
          dragBox.style.left = left + "px";
          dragBox.style.top = top + "px";
          dragBox.style.width = width + "px";
          dragBox.style.height = height + "px";
          hoverTag.style.display = "block";
          hoverTag.textContent = labels.regionLabel + " " + Math.round(width) + "×" + Math.round(height);
          hoverTag.style.left = Math.max(8, left) + "px";
          hoverTag.style.top = Math.max(8, top - 26) + "px";
        }
        return;
      }
      if (draft) return;
      const el = elementAt(e.clientX, e.clientY);
      if (!el || el === hoveredElement) return;
      hoveredElement = el;
      const r = el.getBoundingClientRect();
      if (r.width < 1 || r.height < 1) {
        hideHover();
        return;
      }
      hoverBox.style.display = "block";
      hoverBox.style.left = r.left + "px";
      hoverBox.style.top = r.top + "px";
      hoverBox.style.width = r.width + "px";
      hoverBox.style.height = r.height + "px";

      const info = extractElementInfo(el);
      hoverTag.style.display = "block";
      hoverTag.textContent =
        shortTargetLabel(info, r) + "  " + Math.round(r.width) + "×" + Math.round(r.height);
      const tagTop = r.top > 28 ? r.top - 26 : r.bottom + 6;
      hoverTag.style.left = Math.max(8, Math.min(window.innerWidth - 220, r.left)) + "px";
      hoverTag.style.top = Math.max(8, Math.min(window.innerHeight - 28, tagTop)) + "px";
    });

    shield.addEventListener("pointerdown", (e) => {
      if (!isActive || captureMode || e.button !== 0) return;
      e.preventDefault();
      e.stopPropagation();
      if (draft) {
        closePopover();
      }
      pointerDown = true;
      isDragging = false;
      startX = e.clientX;
      startY = e.clientY;
      downElement = elementAt(e.clientX, e.clientY);
    });

    shield.addEventListener("pointerup", (e) => {
      if (!pointerDown) return;
      e.preventDefault();
      e.stopPropagation();
      pointerDown = false;
      if (isDragging) {
        isDragging = false;
        const left = Math.min(startX, e.clientX);
        const top = Math.min(startY, e.clientY);
        const width = Math.max(10, Math.abs(e.clientX - startX));
        const height = Math.max(10, Math.abs(e.clientY - startY));
        const rect = { x: left, y: top, width, height };
        openPopoverForNew({
          mode: "new",
          kind: "region",
          rect,
          pageRect: toPageRect(rect),
          regionElements: elementsInsideRect(rect),
        });
      } else if (downElement) {
        const r = downElement.getBoundingClientRect();
        const rect = { x: r.left, y: r.top, width: Math.max(8, r.width), height: Math.max(8, r.height) };
        openPopoverForNew({
          mode: "new",
          kind: "element",
          rect,
          pageRect: toPageRect(rect),
          element: extractElementInfo(downElement),
          liveEl: downElement,
        });
      }
      downElement = null;
    });

    function onWindowKeyDown(e) {
      if (!isActive) return;
      if (e.key === "Escape") {
        if (draft) {
          e.preventDefault();
          e.stopPropagation();
          closePopover();
        } else {
          e.preventDefault();
          e.stopPropagation();
          setActive(false);
          emit("exit", {});
        }
      }
    }

    window.addEventListener("keydown", onWindowKeyDown, true);
    window.addEventListener("scroll", scheduleRenderPins, true);
    window.addEventListener("resize", scheduleRenderPins);

    function setActive(next) {
      isActive = Boolean(next);
      shield.style.pointerEvents = isActive && !captureMode ? "auto" : "none";
      hintPill.style.display = isActive && !captureMode ? "block" : "none";
      if (!isActive) {
        hideHover();
        closePopover();
      }
      renderPins();
    }

    function setCaptureMode(on) {
      captureMode = Boolean(on);
      if (captureMode) {
        hideHover();
        popover.style.display = "none";
        dragBox.style.display = "none";
        hintPill.style.display = "none";
        shield.style.pointerEvents = "none";
      } else {
        shield.style.pointerEvents = isActive ? "auto" : "none";
        hintPill.style.display = isActive ? "block" : "none";
        if (draft) popover.style.display = "block";
      }
      renderPins();
    }

    function syncAnnotations(nextList) {
      annotations = Array.isArray(nextList) ? nextList.slice() : [];
      renderPins();
    }

    function focusAnnotation(id) {
      const item = annotations.find((a) => a.id === id);
      if (!item) return;
      let targetEl = liveElements.get(id) || null;
      if (!targetEl && item.kind === "element" && item.element && item.element.selector) {
        try {
          targetEl = document.querySelector(item.element.selector);
          if (targetEl) liveElements.set(id, targetEl);
        } catch {}
      }
      if (targetEl && typeof targetEl.scrollIntoView === "function") {
        targetEl.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
      } else if (item.pageRect) {
        window.scrollTo({
          top: Math.max(0, item.pageRect.y - Math.round(window.innerHeight / 3)),
          left: Math.max(0, item.pageRect.x - 40),
          behavior: "smooth",
        });
      }
      renderPins(id);
      window.setTimeout(() => renderPins(), 900);
    }

    function annotateAtPoint(x, y) {
      setActive(true);
      const el = elementAt(x, y);
      if (!el) return;
      const r = el.getBoundingClientRect();
      const rect = { x: r.left, y: r.top, width: Math.max(8, r.width), height: Math.max(8, r.height) };
      openPopoverForNew({
        mode: "new",
        kind: "element",
        rect,
        pageRect: toPageRect(rect),
        element: extractElementInfo(el),
        liveEl: el,
      });
    }

    function updateLabels(next) {
      if (next && typeof next === "object") {
        labels = { ...labels, ...next };
        hintPill.textContent = labels.hint;
        popInput.placeholder = labels.placeholder;
        btnSave.textContent = labels.save;
        btnCancel.textContent = labels.cancel;
        btnDelete.textContent = labels.delete;
      }
    }

    function destroy() {
      window.removeEventListener("keydown", onWindowKeyDown, true);
      window.removeEventListener("scroll", scheduleRenderPins, true);
      window.removeEventListener("resize", scheduleRenderPins);
      if (rafId) window.cancelAnimationFrame(rafId);
      host.remove();
      try {
        delete window[KEY];
      } catch {}
    }

    Object.defineProperty(window, KEY, {
      value: {
        setActive,
        setCaptureMode,
        syncAnnotations,
        focusAnnotation,
        annotateAtPoint,
        updateLabels,
        destroy,
      },
      configurable: true,
      enumerable: false,
      writable: false,
    });

    setActive(isActive);
    return true;
  })();`;
}

module.exports = { buildAnnotationOverlayScript, DEFAULT_LABELS };
