import { useEffect, useMemo, useRef, useState } from "react";
import { FileText, Loader2, Search, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { fill, useT } from "@/i18n";
import { SettingsRow } from "@/views/settings/SettingsLayout";

const SECTION_DIVIDER = /\r?\n-{10,}\r?\n/;

export interface LicenseSection {
  id: string;
  title: string;
  body: string;
}

/** Split THIRD_PARTY_NOTICES.txt into searchable sections by its horizontal rule. */
export function parseNoticeSections(raw: string): LicenseSection[] {
  const normalized = raw.replace(/\r\n?/g, "\n").trim();
  if (!normalized) return [];
  const blocks = normalized
    .split(SECTION_DIVIDER)
    .map((block) => block.trim())
    .filter(Boolean);
  return blocks.map((block, index) => {
    const firstNewline = block.indexOf("\n");
    const firstLine = (firstNewline === -1 ? block : block.slice(0, firstNewline)).trim();
    const rest = firstNewline === -1 ? "" : block.slice(firstNewline + 1).trim();
    return {
      id: `${index}-${firstLine.slice(0, 48)}`,
      title: firstLine || `#${index + 1}`,
      body: rest || block,
    };
  });
}

export function OpenSourceLicensesModal({ onClose }: { onClose: () => void }) {
  const t = useT();
  const [content, setContent] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [retryCount, setRetryCount] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    void fetch("/THIRD_PARTY_NOTICES.txt", { cache: "no-store" })
      .then(async (res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const text = await res.text();
        if (!cancelled) {
          setContent(text);
          setLoading(false);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setError(t("settings_view.licenses.load_failed"));
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [retryCount, t]);

  useEffect(() => {
    if (!loading && !error) inputRef.current?.focus();
  }, [loading, error]);

  const sections = useMemo(() => (content ? parseNoticeSections(content) : []), [content]);
  const needle = query.trim().toLowerCase();
  const filtered = useMemo(() => {
    if (!needle) return sections;
    return sections.filter(
      (section) =>
        section.title.toLowerCase().includes(needle) ||
        section.body.toLowerCase().includes(needle),
    );
  }, [sections, needle]);

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="open-source-licenses-title"
      data-testid="open-source-licenses-modal"
      className="fixed inset-0 z-[70] flex items-center justify-center bg-background/80 p-4 backdrop-blur-sm sm:p-6"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className="flex max-h-[85vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-border bg-popover text-popover-foreground shadow-lg">
        <header className="flex shrink-0 items-start gap-3 border-b border-border px-5 py-4">
          <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-secondary text-foreground">
            <FileText className="h-4 w-4" aria-hidden />
          </span>
          <div className="min-w-0 flex-1">
            <h2
              id="open-source-licenses-title"
              className="font-display text-base font-semibold tracking-tight text-foreground"
            >
              {t("settings_view.licenses.title")}
            </h2>
            <p className="text-xs text-muted-foreground">
              {t("settings_view.licenses.modal_subtitle")}
            </p>
          </div>
          <Button
            size="sm"
            variant="ghost"
            onClick={onClose}
            aria-label={t("common.close")}
          >
            <X className="h-4 w-4" />
          </Button>
        </header>

        <div className="shrink-0 border-b border-border px-5 py-3">
          <div className="relative flex items-center">
            <Search
              className="pointer-events-none absolute left-3 h-3.5 w-3.5 text-muted-foreground"
              aria-hidden
            />
            <input
              ref={inputRef}
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder={t("settings_view.licenses.search_placeholder")}
              aria-label={t("settings_view.licenses.search_placeholder")}
              data-testid="licenses-search-input"
              className="h-9 w-full rounded-lg border border-border bg-background pl-9 pr-3 text-sm text-foreground placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            />
          </div>
          {!loading && !error && (
            <p className="mt-1.5 text-xs text-muted-foreground" data-testid="licenses-count">
              {fill(t("settings_view.licenses.count"), {
                shown: filtered.length,
                total: sections.length,
              })}
            </p>
          )}
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
          {loading ? (
            <p className="flex items-center gap-2 py-8 text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
              {t("settings_view.licenses.loading")}
            </p>
          ) : error ? (
            <div className="space-y-3 py-6 text-sm">
              <p className="text-destructive">{error}</p>
              <Button
                size="sm"
                variant="outline"
                onClick={() => setRetryCount((n) => n + 1)}
              >
                {t("settings_view.licenses.retry")}
              </Button>
            </div>
          ) : filtered.length === 0 ? (
            <p className="py-8 text-sm text-muted-foreground">
              {t("settings_view.licenses.no_matches")}
            </p>
          ) : (
            <div className="space-y-4">
              {filtered.map((section) => (
                <section
                  key={section.id}
                  className="overflow-hidden rounded-lg border border-border bg-card"
                  data-testid="license-section"
                >
                  <h3 className="border-b border-border bg-secondary/50 px-3 py-2 font-mono text-xs font-semibold text-foreground">
                    {section.title}
                  </h3>
                  <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words px-3 py-2.5 font-mono text-xs leading-relaxed text-muted-foreground">
                    {section.body}
                  </pre>
                </section>
              ))}
            </div>
          )}
        </div>

        <footer className="flex shrink-0 items-center justify-end border-t border-border px-5 py-3">
          <Button size="sm" variant="outline" onClick={onClose}>
            {t("common.close")}
          </Button>
        </footer>
      </div>
    </div>
  );
}

/** Row inside Settings → App settings that opens the in-app licenses viewer. */
export function OpenSourceLicensesRow() {
  const t = useT();
  const [open, setOpen] = useState(false);

  return (
    <>
      <SettingsRow
        title={t("settings_view.licenses.title")}
        description={t("settings_view.licenses.description")}
        testId="settings-open-source-licenses"
        control={
          <Button
            size="sm"
            variant="outline"
            onClick={() => setOpen(true)}
            data-testid="open-source-licenses-button"
          >
            {t("settings_view.licenses.view")}
          </Button>
        }
      />
      {open && <OpenSourceLicensesModal onClose={() => setOpen(false)} />}
    </>
  );
}
