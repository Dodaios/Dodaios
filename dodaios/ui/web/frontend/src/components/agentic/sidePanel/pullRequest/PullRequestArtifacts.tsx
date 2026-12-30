import { useState } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { ChevronRight, CodeXml, ExternalLink, Eye, FileText, LoaderCircle, PackageOpen } from "lucide-react";
import { stillPage } from "@/lib/stillPage";
import { cn } from "@/lib/utils";
import { openWebLink } from "@/components/agentic/sidePanel/browser/ideBrowserLinks";
import { Markdown } from "@/views/codeReview/Markdown";
import { errorKey, getArtifacts, keyOf, urlOf, type Artifact, type Detail } from "@/views/codeReview/api";
import { useT } from "@/i18n";
import { GHOST_XS, Segmented, useAgo, usePrText } from "./pullRequestParts";

/**
 * An HTML report shows as source until the reader asks for the preview, which
 * runs in a sandbox with no scripts, no network origin and no forms.
 */
function HtmlArtifact({ artifact }: { artifact: Artifact & { html: string } }) {
  const t = usePrText();
  const [mode, setMode] = useState<"source" | "preview">("source");
  return <div className="overflow-hidden rounded-lg border border-border">
    <div className="flex items-center border-b border-border p-1.5">
      <Segmented value={mode} onChange={setMode} label={artifact.name} testId="pr-artifact-mode"
        options={[{ value: "source", label: t("artifact_source") }, { value: "preview", label: t("artifact_preview") }]} />
    </div>
    {mode === "preview"
      ? <iframe title={artifact.name} sandbox="" srcDoc={stillPage(artifact.html)} referrerPolicy="no-referrer" className="h-96 w-full bg-white" />
      : <pre className="max-h-96 overflow-auto p-3 font-mono text-[11px] leading-relaxed text-muted-foreground">{artifact.html}</pre>}
  </div>;
}

function ArtifactCard({ pr, artifact }: { pr: Detail; artifact: Artifact }) {
  const t = usePrText();
  const ago = useAgo();
  const [open, setOpen] = useState(true);
  const Icon = artifact.type === "embedded_html" ? CodeXml : FileText;
  const html = artifact.html;
  return <article data-testid="pr-artifact" className="rounded-lg border border-border/60">
    <div className="flex items-center gap-1 px-2 py-1.5">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
        className="flex min-w-0 flex-1 items-center gap-1.5 rounded px-1 py-0.5 text-left text-xs hover:bg-secondary/60">
        <ChevronRight className={cn("h-3.5 w-3.5 shrink-0 text-muted-foreground transition-transform", open && "rotate-90")} />
        <Icon className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
        <span className="truncate font-medium">{artifact.name}</span>
        <span className="shrink-0 text-muted-foreground">{[artifact.author, artifact.updatedAt && ago(artifact.updatedAt)].filter(Boolean).join(" · ")}</span>
      </button>
      <button type="button" aria-label={t("open_github")} title={t("open_github")} className={GHOST_XS}
        onClick={() => void openWebLink(`${urlOf(pr)}/artifacts`)}><ExternalLink className="h-3 w-3" /></button>
    </div>
    {open && <div className="px-3 pb-3">
      {artifact.markdown !== null ? <div className="text-xs [&_.cr-prose]:text-xs"><Markdown text={artifact.markdown} /></div>
        : html !== null ? <HtmlArtifact artifact={{ ...artifact, html }} />
          : <button type="button" className={GHOST_XS} onClick={() => void openWebLink(`${urlOf(pr)}/artifacts`)}>
            <Eye className="h-3 w-3" />{t("artifact_too_large")}
          </button>}
    </div>}
  </article>;
}

/** What tools attached to the pull request's current head: notes and HTML reports. */
export function PullRequestArtifacts({ pr }: { pr: Detail }) {
  const t = usePrText();
  const review = useT();
  const query = useInfiniteQuery({
    queryKey: ["code-review", "artifacts", keyOf(pr), pr.headRefOid], initialPageParam: 1,
    queryFn: ({ pageParam }) => getArtifacts(pr, pageParam),
    getNextPageParam: (last, pages) => (last.more ? pages.length + 1 : undefined),
    retry: false, staleTime: 60_000,
  });
  const rows = query.data?.pages.flatMap((page) => page.rows) ?? [];
  if (query.isPending) return <div className="flex items-center gap-2 p-4 text-xs text-muted-foreground"><LoaderCircle className="h-3.5 w-3.5 animate-spin" />{t("loading")}</div>;
  if (query.isError) return <p role="alert" className="p-4 text-xs text-muted-foreground">{review("ide_review." + errorKey(query.error))}</p>;
  if (rows.length === 0) {
    return <div data-testid="pr-artifacts-empty" className="flex flex-col items-center gap-2 px-6 py-12 text-center text-xs text-muted-foreground">
      <PackageOpen className="h-5 w-5" />
      <p>{t("artifacts_none", { sha: pr.headRefOid.slice(0, 7) })}</p>
    </div>;
  }
  return <div data-testid="pr-artifacts" className="space-y-3 p-4">
    {rows.map((artifact) => <ArtifactCard key={artifact.number} pr={pr} artifact={artifact} />)}
    {query.hasNextPage && <button type="button" className={cn(GHOST_XS, "w-full justify-center")} disabled={query.isFetchingNextPage}
      onClick={() => void query.fetchNextPage()}>{t("show_more")}</button>}
  </div>;
}
