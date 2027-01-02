import type { FormEvent, ReactNode } from "react";
import { ArrowRight, ArrowUpRight, Globe, Search } from "lucide-react";
import { useT } from "@/i18n";
import {
  BROWSER_SEARCH_ENGINES,
  browserShortcuts,
  setBrowserSearchEngine,
  type BrowserSearchEngineId,
} from "./browserAddress";

interface BrowserStartPageProps {
  title: string;
  address: string;
  onAddressChange: (value: string) => void;
  onSubmit: (event: FormEvent) => void;
  onOpenShortcut: (url: string) => void;
  searchEngine: BrowserSearchEngineId;
  onSearchEngineChange: (engine: BrowserSearchEngineId) => void;
  addressInput?: ReactNode;
}

const submitBtn =
  "shrink-0 rounded-md p-1.5 text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-40";

export function BrowserStartPage({
  title,
  address,
  onAddressChange,
  onSubmit,
  onOpenShortcut,
  searchEngine,
  onSearchEngineChange,
  addressInput,
}: BrowserStartPageProps) {
  const t = useT();

  return (
    <div className="flex h-full flex-col overflow-y-auto bg-gradient-to-b from-muted/40 to-background p-4">
      <div className="mx-auto my-auto w-full max-w-lg py-5">
        <h2 className="mb-5 flex items-center gap-3 text-2xl font-semibold tracking-tight">
          <Globe aria-hidden size={26} className="text-muted-foreground" />
          {title}
        </h2>
        <form
          onSubmit={onSubmit}
          className="flex h-12 items-center rounded-xl border border-border bg-background px-3 shadow-sm focus-within:ring-2 focus-within:ring-ring"
        >
          <Search size={16} aria-hidden className="shrink-0 text-muted-foreground" />
          {addressInput ?? (
            <input
              className="h-full min-w-0 flex-1 rounded-md bg-transparent px-2 text-sm outline-none"
              value={address}
              onChange={(event) => onAddressChange(event.target.value)}
              aria-label={t("ide_side_panel.browser.address")}
              placeholder={t("ide_side_panel.browser.placeholder")}
              autoComplete="off"
              spellCheck={false}
            />
          )}
          <button
            type="submit"
            className={submitBtn}
            disabled={!address.trim()}
            aria-label={t("ide_side_panel.browser.address")}
          >
            <ArrowRight size={16} />
          </button>
        </form>
        <div
          role="radiogroup"
          aria-label={t("ide_side_panel.browser.search_engine")}
          data-testid="browser-search-engine-picker"
          className="mt-3 flex flex-wrap items-center gap-1.5 text-xs"
        >
          <span className="mr-1 text-muted-foreground">
            {t("ide_side_panel.browser.search_engine")}:
          </span>
          {BROWSER_SEARCH_ENGINES.map((engine) => {
            const selected = engine.id === searchEngine;
            return (
              <button
                key={engine.id}
                type="button"
                role="radio"
                aria-checked={selected}
                data-testid={`browser-search-engine-${engine.id}`}
                onClick={() => {
                  onSearchEngineChange(engine.id);
                  setBrowserSearchEngine(engine.id);
                }}
                className={`rounded-md px-2 py-1 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                  selected
                    ? "bg-secondary font-medium text-foreground ring-1 ring-border/70"
                    : "text-muted-foreground hover:bg-secondary/60 hover:text-foreground"
                }`}
              >
                {engine.name}
              </button>
            );
          })}
        </div>
        <div className="mt-4 grid grid-cols-[repeat(auto-fit,minmax(7rem,1fr))] gap-2">
          {browserShortcuts.map((site) => (
            <button
              key={site.name}
              type="button"
              onClick={() => onOpenShortcut(site.url)}
              title={site.url}
              className="flex items-center justify-between gap-2 rounded-lg border border-border/70 bg-background px-3 py-2 text-sm hover:bg-secondary focus-visible:ring-2 focus-visible:ring-ring"
            >
              {site.name}
              <ArrowUpRight size={14} aria-hidden className="text-muted-foreground" />
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
