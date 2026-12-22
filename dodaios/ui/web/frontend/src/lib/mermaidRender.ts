import DOMPurify from "dompurify";

import type { VisualSkin } from "@/components/outputs/RenderedFence";

export const MAX_MERMAID_CHARS = 20_000;

/** Load just the diagram grammar in use. The result goes into the sandboxed visual frame. */
export async function renderMermaid(code: string, skin: VisualSkin, surface: string): Promise<string> {
  if (code.length > MAX_MERMAID_CHARS) throw new Error("diagram too long");
  const { renderAsync } = await import("pele/lazy");
  const { svg } = await renderAsync(code, {
    links: false,
    images: false,
    autoDirection: false,
    fontFamily: "system-ui, sans-serif",
  });
  const fragment = DOMPurify.sanitize(svg, {
    USE_PROFILES: { svg: true, svgFilters: true },
    FORBID_TAGS: ["a", "image", "foreignObject", "style"],
    FORBID_ATTR: ["href", "xlink:href", "src", "srcset"],
    RETURN_DOM_FRAGMENT: true,
  });
  const drawing = fragment?.querySelector("svg");
  if (!drawing) throw new Error("missing diagram");
  const palette = {
    bg: surface, fg: skin.fg, muted: skin.muted, line: skin.muted,
    border: skin.muted, surface: skin.surface, "surface-alt": skin.line, accent: skin.accent,
  };
  for (const [name, value] of Object.entries(palette)) drawing.style.setProperty(`--pele-${name}`, value);
  return drawing.outerHTML;
}
