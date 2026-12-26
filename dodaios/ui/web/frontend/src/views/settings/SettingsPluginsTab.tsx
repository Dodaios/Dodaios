import { lazy, Suspense, useState } from "react";
import { Loader2 } from "lucide-react";

import { ConnectorIcon, PluginIcon, SkillIcon } from "@/components/icons/sectionIcons";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import type { PluginArea } from "@/views/PluginsDialog";

const PluginsView = lazy(() =>
  import("@/views/PluginsView").then((m) => ({ default: m.PluginsView })),
);
const McpsView = lazy(() =>
  import("@/views/McpsView").then((m) => ({ default: m.McpsView })),
);
const SkillsView = lazy(() =>
  import("@/views/SkillsView").then((m) => ({ default: m.SkillsView })),
);

const AREAS: readonly { id: PluginArea; labelKey: string; Icon: typeof PluginIcon }[] = [
  { id: "plugins", labelKey: "nav.plugins", Icon: PluginIcon },
  { id: "mcps", labelKey: "nav.mcps", Icon: ConnectorIcon },
  { id: "skills", labelKey: "nav.skills", Icon: SkillIcon },
];

function AreaFallback() {
  return (
    <div
      className="flex h-full w-full items-center justify-center"
      role="status"
      aria-busy="true"
    >
      <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" aria-hidden />
    </div>
  );
}

/**
 * Plugins, MCPs & Skills hosted directly inside the Settings modal's content
 * pane, with a compact area switcher at the top so the user stays inside the
 * Settings rail while managing extensions.
 */
export function SettingsPluginsTab({ initialArea = "plugins" }: { initialArea?: PluginArea }) {
  const t = useT();
  const [area, setArea] = useState<PluginArea>(initialArea);

  return (
    <div data-testid="settings-plugins-tab" className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 items-center justify-between gap-3 border-b border-border/70 px-6 py-3">
        <div
          role="tablist"
          aria-label={t("nav.extensions")}
          className="inline-flex items-center gap-0.5 rounded-lg border border-border/80 bg-secondary/45 p-0.5"
        >
          {AREAS.map(({ id, labelKey, Icon }) => {
            const active = area === id;
            return (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={active}
                data-testid={`settings-plugins-area-${id}`}
                onClick={() => setArea(id)}
                className={cn(
                  "inline-flex h-7 items-center gap-1.5 rounded-md px-2.5 text-[13px] font-medium transition-colors",
                  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  active
                    ? "bg-card text-foreground-strong shadow-rim"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden />
                <span>{t(labelKey)}</span>
              </button>
            );
          })}
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-hidden">
        <Suspense fallback={<AreaFallback />}>
          {area === "plugins" && <PluginsView />}
          {area === "mcps" && <McpsView />}
          {area === "skills" && <SkillsView />}
        </Suspense>
      </div>
    </div>
  );
}
