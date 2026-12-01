import { useState } from "react";
import { translate } from "@/i18n";
import { cn } from "@/lib/utils";
import { bundledPluginLogo as bundledLogo } from "@/lib/pluginLogos";
import { LONGEVITY_LABEL } from "@/views/plugins/pluginText";
import type { Plugin } from "@/views/plugins/pluginTypes";

// --- Brand marks -----------------------------------------------------------
// Three tiers, tried in order, so a card is never blank and never a broken
// image:
//   1. a full-colour SVG bundled in the app (offline-safe, no third party)
//   2. the Simple Icons glyph in white on the brand's own colour tile
//   3. a monogram on the brand tile — used when tier 2 cannot load at all
//      (offline, locked-down network, or an icon the CDN has dropped)
// Tier 2 is what makes the store look intentional before every brand mark has
// been sourced: a coloured tile with a white glyph reads as a product decision,
// a black glyph on a white square reads as a placeholder.
const DEFAULT_BRAND_TILE = "#3F3F46";

function brandTile(p: { logoColor?: string }): string {
  const raw = (p.logoColor ?? "").trim();
  if (!raw) return DEFAULT_BRAND_TILE;
  return raw.startsWith("#") ? raw : `#${raw}`;
}

/** Pick a glyph colour that stays legible on the brand tile. A few brand
 *  colours are near-white (and a couple are near-black), so a fixed white
 *  glyph would vanish on them. */
function glyphColor(tileHex: string): string {
  const hex = tileHex.replace("#", "");
  if (hex.length !== 6) return "ffffff";
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
  const lin = (c: number) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  const luminance = 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
  return luminance > 0.6 ? "111111" : "ffffff";
}

function resolveLogoUrl(p: {
  id?: string;
  logoUrl?: string;
  logoSlug: string;
  logoColor?: string;
}): string {
  const bundled = p.id ? bundledLogo(p.id) : undefined;
  if (bundled) return bundled;
  if (p.logoUrl) return p.logoUrl;
  return `https://cdn.simpleicons.org/${p.logoSlug}/${glyphColor(brandTile(p))}`;
}

/** True when the mark is a full-colour asset that must sit on a neutral tile
 *  rather than on the brand colour (its own colours already carry the brand). */
function isFullColourMark(p: { id?: string; logoUrl?: string }): boolean {
  return Boolean((p.id && bundledLogo(p.id)) || p.logoUrl);
}

export function BrandTile({ plugin, size = "md" }: { plugin: Plugin; size?: "xs" | "sm" | "md" | "row" | "hero" }) {
  const [failed, setFailed] = useState(false);
  const tile = brandTile(plugin);
  const fullColour = isFullColourMark(plugin);
  const showMonogram = failed || !plugin.logoSlug;
  const small = size === "sm" || size === "xs";

  return (
    <div
      className={cn(
        "grid shrink-0 place-items-center overflow-hidden rounded-lg border",
        size === "xs" ? "h-6 w-6 rounded-md" : small ? "h-7 w-7 rounded-md" : size === "hero" ? "h-14 w-14 rounded-2xl" : size === "row" ? "h-12 w-12 rounded-xl" : "h-10 w-10",
        // White app-icon tiles follow the reference in either interface theme.
        // Existing white monochrome marks are inverted below, keeping their
        // original geometry legible without recolouring multicolour artwork.
        fullColour && !showMonogram
          ? "bg-[hsl(var(--plugin-icon-surface))]"
          : "border-border/60",
      )}
      style={fullColour && !showMonogram ? undefined : { backgroundColor: tile }}
    >
      {showMonogram ? (
        <span
          className={cn("font-semibold", small ? "text-xs" : size === "hero" ? "text-xl" : "text-sm")}
          style={{ color: `#${glyphColor(tile)}` }}
        >
          {plugin.name.slice(0, 1).toUpperCase()}
        </span>
      ) : (
        <img
          src={resolveLogoUrl(plugin)}
          alt=""
          className={cn(
            fullColour
              ? (size === "xs" ? "h-4 w-4" : small ? "h-5 w-5" : size === "hero" ? "h-10 w-10" : size === "row" ? "h-8 w-8" : "h-7 w-7")
              : size === "xs" ? "h-3.5 w-3.5" : small ? "h-3.5 w-3.5" : size === "hero" ? "h-8 w-8" : "h-5 w-5",
            ["github", "vercel", "notion", "cal_com"].includes(plugin.id) && "invert",
          )}
          loading="lazy"
          onError={() => setFailed(true)}
        />
      )}
    </div>
  );
}

/** How long the connection will last, stated BEFORE the user connects.
 *
 *  Most providers keep a connection alive indefinitely; a few force a periodic
 *  re-login and no amount of engineering on our side can extend that. Saying so
 *  is the difference between an informed choice and a connection that quietly
 *  dies weeks later. `provider_limited` carries a note explaining how often — a
 *  warning without an answer would be worse than none.
 */
/** "Not yet proven end to end." Built-in plugins only: a marketplace or
 *  self-uploaded plugin already carries its own not-reviewed badge. Theme
 *  tokens only, so it reads in light and dark mode. */
export function PreviewBadge({ plugin }: { plugin: Plugin }) {
  if (plugin.acceptance !== "preview" || plugin.fromMarketplace || plugin.selfUploaded) {
    return null;
  }
  const title = translate("plugins_view.preview_tooltip");
  return (
    <span
      title={title}
      aria-label={title}
      className="shrink-0 rounded-full border border-border px-1.5 text-micro font-medium text-muted-foreground"
    >
      {translate("plugins_view.preview_badge")}
    </span>
  );
}

export function LongevityBadge({ plugin }: { plugin: Plugin }) {
  const limited = plugin.longevity === "provider_limited";
  return (
    <span
      title={plugin.longevityNote ?? translate(LONGEVITY_LABEL[plugin.longevity])}
      className={cn(
        "text-micro font-medium ",
        limited ? "text-foreground/80" : "text-muted-foreground/45",
      )}
    >
      {translate(LONGEVITY_LABEL[plugin.longevity])}
    </span>
  );
}
