import { useEffect, useRef } from "react";
import { ImageUp, Monitor, RotateCcw } from "lucide-react";
import { clsx } from "clsx";

import { useT } from "@/i18n";
import { useEventStore } from "@/store/events";
import { useWallpaperStore } from "@/hooks/useWallpaper";

/**
 * Wallpaper selector inside the tiling layout menu. Split into its own lazy
 * chunk so `useWallpaperStore` and the file upload UI stay out of the startup
 * entry bundle until the menu is actually opened.
 */
export function LayoutWallpaperSection() {
  const t = useT();
  const file = useRef<HTMLInputElement>(null);
  const source = useWallpaperStore((s) => s.source);

  useEffect(() => {
    void useWallpaperStore.getState().refresh();
  }, []);

  const toast = (ok: boolean, okKey: string, failKey: string) =>
    useEventStore.getState().pushToast(ok ? "success" : "error", t(ok ? okKey : failKey));

  return (
    <>
      <div className="my-3 h-px bg-border" />
      <p className="mb-2 text-meta font-medium text-foreground-strong">{t("tiling.background")}</p>
      <div className="flex flex-col gap-1">
        <button
          type="button"
          data-testid="wallpaper-desktop"
          className={clsx(
            "flex h-8 items-center gap-2 rounded-md px-2 text-left text-meta transition-colors hover:bg-secondary",
            source !== "custom" ? "text-foreground-strong" : "text-foreground",
          )}
          onClick={async () => {
            if (source === "custom") {
              toast(await useWallpaperStore.getState().reset(), "tiling.background_reset", "tiling.background_failed");
            }
          }}
        >
          <Monitor aria-hidden className="h-4 w-4 shrink-0" />
          <span className="min-w-0 flex-1">{t("tiling.background_desktop")}</span>
          {source !== "custom" && <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-primary" />}
        </button>
        <button
          type="button"
          data-testid="wallpaper-custom"
          className={clsx(
            "flex h-8 items-center gap-2 rounded-md px-2 text-left text-meta transition-colors hover:bg-secondary",
            source === "custom" ? "text-foreground-strong" : "text-foreground",
          )}
          onClick={() => file.current?.click()}
        >
          <ImageUp aria-hidden className="h-4 w-4 shrink-0" />
          <span className="min-w-0 flex-1">
            {t(source === "custom" ? "tiling.background_change" : "tiling.background_custom")}
          </span>
          {source === "custom" && <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-primary" />}
        </button>
        {source === "custom" && (
          <button
            type="button"
            className="flex h-8 items-center gap-2 rounded-md px-2 text-left text-meta text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
            onClick={async () =>
              toast(await useWallpaperStore.getState().reset(), "tiling.background_reset", "tiling.background_failed")
            }
          >
            <RotateCcw aria-hidden className="h-4 w-4 shrink-0" />
            <span>{t("tiling.background_use_desktop")}</span>
          </button>
        )}
        {source === "none" && (
          <p className="px-2 text-[11px] leading-4 text-muted-foreground">{t("tiling.background_none")}</p>
        )}
      </div>
      <input
        ref={file}
        type="file"
        accept="image/png,image/jpeg,image/webp,image/gif,image/bmp"
        className="hidden"
        onChange={async (event) => {
          const picked = event.target.files?.[0];
          event.target.value = "";
          if (!picked) return;
          toast(await useWallpaperStore.getState().upload(picked), "tiling.background_saved", "tiling.background_failed");
        }}
      />
    </>
  );
}
