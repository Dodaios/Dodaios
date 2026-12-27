import { useT } from "@/i18n";
import type { Investigation } from "@/lib/folioApi";

function sourceLink(ref: string, quote: string, revision: string, repo: string): string | undefined {
  if (ref.startsWith("https://")) return ref.split("#")[0] + "#:~:text=" + encodeURIComponent(quote);
  const local = /^(.+):(\d+)$/.exec(ref);
  if (!local || !/^[\w.-]+\/[\w.-]+$/.test(repo) || !/^[a-f0-9]{40,64}$/.test(revision)) return undefined;
  const path = local[1].split("/").map(encodeURIComponent).join("/");
  return `https://github.com/${repo}/blob/${revision}/${path}#L${local[2]}`;
}

export function ResearchDetail({ item, repo }: { item: Investigation; repo: string }) {
  const t = useT();
  return (
    <article className="space-y-5 px-8 py-6 text-reading" data-testid="folio-research-detail">
      <header>
        <p className="text-meta text-muted-foreground">{t(`folio.research.${item.state}`)}</p>
        <h2 className="text-page font-semibold">{item.question}</h2>
      </header>
      <p>{item.why}</p>
      {item.finding && <p>{item.finding}</p>}
      {item.options.length > 0 && <ul className="list-disc space-y-1 pl-5">
        {item.options.map((option, i) => <li key={i}>{option}</li>)}
      </ul>}
      {item.review && <p>{item.review}</p>}
      {item.next && <p>{item.next}</p>}
      {item.result && <p><code>{item.result.path}</code> · {item.result.before} → {item.result.after}</p>}
      {item.references.length > 0 && <section>
        <h3 className="mb-2 font-semibold">{t("folio.research.references")}</h3>
        <ul className="space-y-3">{item.references.map(({ ref, quote }, i) => {
          const href = sourceLink(ref, quote, item.revision, repo);
          return (
          <li key={i} className="break-words">
            {href
              ? <a href={href} target="_blank" rel="noreferrer" className="text-accent underline">{ref}</a>
              : <code className="text-meta">{ref} · {item.revision.slice(0, 8)}</code>}
            <blockquote className="mt-1 border-l border-border pl-3">{quote}</blockquote>
          </li>
        );})}</ul>
      </section>}
      {item.unread.length > 0 && <details><summary>{t("folio.research.unread")}</summary>
        <ul>{item.unread.map((url) => <li key={url} className="break-all">{url}</li>)}</ul>
      </details>}
    </article>
  );
}
