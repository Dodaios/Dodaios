import { useMemo } from "react";
import { BookOpen, ExternalLink, Github, Home } from "lucide-react";

import { useT } from "@/i18n";
import { safeWebUrl } from "@/lib/externalLinkGuard";
import { cn } from "@/lib/utils";
import type { LinkHealthEntry } from "@/hooks/useSkills";

interface LinkFieldSpec {
  key: "homepage_url" | "source_url" | "docs_url";
  /** Translation key, translated where rendered. */
  label: string;
  icon: typeof Home;
}

const LINK_FIELDS: LinkFieldSpec[] = [
  { key: "homepage_url", label: "skills_view.link_homepage", icon: Home },
  { key: "source_url", label: "skills_view.link_source", icon: Github },
  { key: "docs_url", label: "skills_view.link_docs", icon: BookOpen },
];

export function SkillLinks({
  frontmatter,
  health,
}: {
  frontmatter: Record<string, unknown> | null;
  health: Partial<Record<"homepage_url" | "source_url" | "docs_url", LinkHealthEntry | null>> | null;
}) {
  const t = useT();
  if (!frontmatter) return null;
  const visible = LINK_FIELDS.filter((f) => safeWebUrl(String(frontmatter[f.key] ?? "")) !== null);
  if (visible.length === 0) return null;
  return (
    <div className="mt-4 flex flex-wrap items-center gap-2">
      {visible.map((f) => {
        const url = safeWebUrl(String(frontmatter[f.key])) ?? "";
        const h = health?.[f.key] ?? null;
        const Icon = f.icon;
        return (
          <a
            key={f.key}
            href={url}
            target="_blank"
            rel="noopener noreferrer"
            className="group flex items-center gap-1.5 rounded-md border border-border bg-background px-2 py-1 text-xs text-foreground hover:bg-muted"
            title={url}
          >
            <Icon className="h-3 w-3 text-muted-foreground" />
            <span className="max-w-[180px] truncate">{t(f.label)}</span>
            <LinkHealthChip entry={h} />
            <ExternalLink className="h-3 w-3 text-muted-foreground opacity-0 group-hover:opacity-100" />
          </a>
        );
      })}
    </div>
  );
}

function LinkHealthChip({ entry }: { entry: LinkHealthEntry | null }) {
  const t = useT();
  const { color, label } = useMemo(() => {
    if (!entry) return { color: "bg-muted-foreground/40", label: t("skills_view.link_not_checked") };
    if (entry.status === 0) return { color: "bg-destructive", label: t("skills_view.link_no_network") };
    if (entry.ok) return { color: "bg-muted-foreground", label: `HTTP ${entry.status}` };
    return { color: "bg-destructive", label: `HTTP ${entry.status}` };
  }, [entry, t]);
  const stale = entry && !entry.fresh;
  return (
    <span
      className={cn(
        "h-2 w-2 rounded-full",
        color,
        stale && "animate-pulse opacity-60",
      )}
      title={`${label}${stale ? t("skills_toast.stale_refreshing") : ""}`}
      aria-label={label}
    />
  );
}
