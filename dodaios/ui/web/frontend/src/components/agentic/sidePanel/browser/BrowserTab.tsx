import { useContext, useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, ExternalLink, Globe, MessageSquarePlus, RotateCw, Search, ArrowUpRight } from "lucide-react";
import { useLocaleChunk, useT } from "@/i18n";
import { hasElectronBrowserBridge, type BrowserAnnotation, type BrowserAnnotationDraft } from "@/lib/electronBrowser";
import { openExternalUrl } from "@/lib/openExternal";
import { BrandedSelect } from "@/components/ui/select";
import { BrowserCanvas } from "@/components/society/card/BrowserCanvas";
import { useBrowserView } from "@/components/society/card/useBrowserView";
import { SidePanelOnScreen } from "../sidePanelOnScreen";
import { browserFrameSandbox, browserShortcuts, isLocalBrowserAddress, localPreviewUrl, readBrowserInput, wordFromBrokenAddress } from "./browserAddress";
import { burnAnnotationsOntoCanvas, resolveActiveComposerTarget, useBrowserAnnotationsStore } from "./browserAnnotations";
import { BrowserAnnotationComposer } from "./BrowserAnnotationComposer";
import { BrowserAnnotationsBar } from "./BrowserAnnotationsBar";
import { FallbackAnnotationOverlay } from "./FallbackAnnotationOverlay";
import { pageSizeFor, useOnScreen, useSettledSize } from "./browserViewport";
import { useIdeBrowserLinkStore } from "./ideBrowserLinks";
import { NativeBrowserUpgradeBanner } from "./NativeBrowserUpgradeBanner";
import { NativeElectronBrowser } from "./NativeElectronBrowser";

const URL_KEY = "jarvis.agenticIde.browserUrl.v1";
const button = "shrink-0 rounded-md p-1.5 hover:bg-secondary disabled:opacity-40";

function restoredAddress() {
  try {
    const value = localStorage.getItem(URL_KEY) || "";
    return /^https?:\/\//i.test(value) ? value : "";
  } catch {
    return "";
  }
}

function remember(url: string) {
  try {
    localStorage.setItem(URL_KEY, url);
  } catch {
    // Browsing also works with storage disabled.
  }
}

export function BrowserTab() {
  if (hasElectronBrowserBridge()) {
    return <NativeElectronBrowser />;
  }
  return <FallbackBrowserTab />;
}

function FallbackBrowserTab() {
  useLocaleChunk("society");
  const t = useT();
  const [stored] = useState(restoredAddress);
  const oldSearch = wordFromBrokenAddress(stored);
  const [address, setAddress] = useState(oldSearch || stored);
  const [url, setUrl] = useState(oldSearch ? "" : stored);
  const [requested, setRequested] = useState<string | null>(null);
  const restored = useRef(false);
  const claimed = useRef(false);
  const [reloadId, setReloadId] = useState(0);
  const [annotateMode, setAnnotateMode] = useState(false);
  const [annotations, setAnnotations] = useState<BrowserAnnotation[]>([]);
  const [activeDraft, setActiveDraft] = useState<BrowserAnnotationDraft | null>(null);
  const [highlightedId, setHighlightedId] = useState<string | null>(null);
  const sentNonce = useBrowserAnnotationsStore((store) => store.sentNonce);
  const lastSentNonceRef = useRef(sentNonce);
  const liveBundleId = "live:fallback-browser";
  const input = useRef<HTMLInputElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const localPage = localPreviewUrl(url);
  const local = localPage !== null;
  const visible = useOnScreen(stage);
  const active = useContext(SidePanelOnScreen);
  const { state, canvas, control, repaint } = useBrowserView("ide-browser-panel", active && visible && !!url && !local, true);
  const size = useSettledSize(stage);
  const pending = useIdeBrowserLinkStore((store) => store.pending);

  function open(next: string) {
    setAddress(next);
    setUrl(next);
    remember(next);
    claimed.current = false;
    setRequested(isLocalBrowserAddress(next) ? null : next);
    setReloadId((id) => id + 1);
  }

  useEffect(() => {
    if (sentNonce === lastSentNonceRef.current) return;
    lastSentNonceRef.current = sentNonce;
    setAnnotations([]);
    setActiveDraft(null);
    setAnnotateMode(false);
  }, [sentNonce]);

  useEffect(() => {
    if (!pending) return;
    useIdeBrowserLinkStore.getState().take(pending.id);
    open(pending.url);
  }, [pending]);

  useEffect(() => {
    if (!state.ready) {
      restored.current = false;
      claimed.current = false;
    }
    if (!url || !state.ready || state.controlPending || local || !active || !visible) return;
    if (!state.manual) {
      if (!claimed.current) {
        claimed.current = true;
        control("takeover", { enabled: true });
      }
      return;
    }
    const next = requested || (!restored.current && (!state.url || state.url === "about:blank") && url);
    restored.current = true;
    if (next) {
      control("navigate", { url: next });
      setRequested(null);
    }
  }, [state.ready, state.controlPending, state.manual, state.url, requested, url, local, active, visible, control]);

  useEffect(() => {
    if (local || requested || !/^https?:\/\//i.test(state.url)) return;
    remember(state.url);
    if (document.activeElement !== input.current) setAddress(state.url);
  }, [state.url, local, requested]);

  useEffect(() => {
    if (size && state.ready && !local) control("viewport", pageSizeFor(size));
  }, [size, state.ready, local, control]);

  const title = t("ide_side_panel.tabs.browser");
  const addressField = <input ref={input} data-testid="ide-browser-address"
    className="h-full min-w-0 flex-1 rounded-md bg-transparent px-2 text-sm outline-none"
    value={address} onChange={(event) => setAddress(event.target.value)} onFocus={(event) => event.target.select()}
    aria-label={t("ide_side_panel.browser.address")} placeholder={t("ide_side_panel.browser.placeholder")}
    autoComplete="off" spellCheck={false} />;
  function navigate(event: React.FormEvent) {
    event.preventDefault();
    const entry = readBrowserInput(address);
    if (entry) {
      input.current?.blur();
      open(entry.url);
    }
  }

  function syncFallbackToComposer(nextList: BrowserAnnotation[]) {
    const target = resolveActiveComposerTarget();
    if (!target) return;
    if (nextList.length === 0) {
      useBrowserAnnotationsStore.getState().removeBundle(target, liveBundleId);
      return;
    }
    const stageRect = stage.current?.getBoundingClientRect();
    const screenshotDataUrl = !local
      ? burnAnnotationsOntoCanvas(canvas.current, nextList, stageRect?.width ?? 0, stageRect?.height ?? 0)
      : "";
    useBrowserAnnotationsStore.getState().upsertLiveBundle(target, {
      id: liveBundleId,
      url: local ? url : state.url || url,
      annotations: nextList,
      screenshotDataUrl: screenshotDataUrl || undefined,
    });
  }

  function saveFallbackDraft(comment: string) {
    if (!activeDraft) return;
    let next: BrowserAnnotation[];
    if (activeDraft.mode === "edit" && activeDraft.annotationId) {
      next = annotations.map((a) => (a.id === activeDraft.annotationId ? { ...a, comment } : a));
    } else {
      const id = `ann_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
      const item: BrowserAnnotation = {
        id,
        number: annotations.length + 1,
        kind: activeDraft.kind,
        url: activeDraft.url || (local ? url : state.url || url),
        comment,
        rect: activeDraft.rect,
        pageRect: activeDraft.pageRect,
        viewport: activeDraft.viewport,
        createdAt: Date.now(),
      };
      next = [...annotations, item];
    }
    setAnnotations(next);
    setActiveDraft(null);
    syncFallbackToComposer(next);
  }

  return <section data-testid="ide-browser-tab" className="flex h-full min-h-0 flex-col">
    <NativeBrowserUpgradeBanner />
    {url && <form className="flex h-10 shrink-0 items-center gap-1 border-b border-border/60 px-2" onSubmit={navigate}>
      {([["back", ArrowLeft, t("topbar.nav_back")], ["forward", ArrowRight, t("topbar.nav_forward")],
        ["reload", RotateCw, t("ide_side_panel.browser.reload")]] as const).map(([op, Icon, label]) =>
        <button key={op} type="button" className={button} aria-label={label} title={label}
          disabled={local ? op !== "reload" : !state.manual} onClick={() => local ? setReloadId((id) => id + 1) : control(op)}>
          <Icon size={15} />
        </button>)}
      <div className="flex h-7 min-w-0 flex-1 rounded-md border bg-background focus-within:ring-1 focus-within:ring-ring">{addressField}</div>
      <button type="button" data-testid="fallback-browser-annotate-toggle"
        className={`${button} relative ${annotateMode || annotations.length > 0 ? "bg-secondary text-foreground" : ""}`}
        aria-pressed={annotateMode} aria-label={t("ide_side_panel.browser.annotate")} title={t("ide_side_panel.browser.annotate_title")}
        onClick={() => setAnnotateMode((v) => !v)}>
        <MessageSquarePlus size={15} />
        {annotations.length > 0 && (
          <span className="absolute -right-0.5 -top-0.5 inline-flex h-3.5 min-w-3.5 items-center justify-center rounded-full bg-foreground px-1 text-[9px] font-semibold tabular-nums text-background">
            {annotations.length}
          </span>
        )}
      </button>
      <button type="button" className={button} disabled={!url} aria-label={t("ide_side_panel.browser.open_external")}
        onClick={() => void openExternalUrl(local ? url : state.url || url)}><ExternalLink size={15} /></button>
    </form>}
    {url && <BrowserAnnotationsBar
      annotateMode={annotateMode}
      annotations={annotations}
      attaching={false}
      onFocus={(id) => { setHighlightedId(id); window.setTimeout(() => setHighlightedId(null), 900); }}
      onRemove={(id) => {
        const next = annotations.filter((a) => a.id !== id).map((a, idx) => ({ ...a, number: idx + 1 }));
        setAnnotations(next);
        if (activeDraft?.annotationId === id) setActiveDraft(null);
        syncFallbackToComposer(next);
      }}
      onClear={() => { setAnnotations([]); setActiveDraft(null); syncFallbackToComposer([]); }}
      onToggleMode={() => { setAnnotateMode((v) => !v); setActiveDraft(null); }}
    />}
    {!local && state.tabs.length > 1 && <BrandedSelect value={state.target}
      ariaLabel={t("society.browser_live.tabs")} disabled={!state.manual}
      options={state.tabs.map((tab) => ({ value: tab.id, label: tab.url || "about:blank" }))}
      onValueChange={(target) => control("tab", { target })} />}
    {!local && state.dialog && <div role="alert" className="flex items-center gap-2 p-2 text-sm">
      {state.dialog.message}
      <button onClick={() => control("dialog", { accept: true })}>{t("agent_browser.allow")}</button>
      <button onClick={() => control("dialog", { accept: false })}>{t("agent_browser.deny")}</button>
    </div>}
    {!local && state.error && <p role="alert" className="p-2 text-sm">{state.error}</p>}
    <div ref={stage} className="relative min-h-0 flex-1 overflow-hidden">
      {localPage ? <iframe key={reloadId} src={localPage} data-testid="ide-browser-frame" title={title}
        className="h-full w-full border-0 bg-white" sandbox={browserFrameSandbox(localPage)} referrerPolicy="no-referrer" />
        : url ? <div data-testid="ide-browser-live" className="h-full w-full">
          <BrowserCanvas canvas={canvas} control={control} state={state} live scrollOnHover fill ariaLabel={title} repaint={repaint} />
          {!state.ready && <div role="status" className="absolute inset-0 grid place-items-center bg-background text-sm text-muted-foreground">
            {t("agent_browser.connecting")}
          </div>}
        </div> : <div className="flex h-full flex-col overflow-y-auto bg-gradient-to-b from-muted/40 to-background p-4">
          <div className="mx-auto my-auto w-full max-w-lg py-5">
            <h2 className="mb-5 flex items-center gap-3 text-2xl font-semibold tracking-tight">
              <Globe aria-hidden size={26} className="text-muted-foreground" />{title}
            </h2>
            <form onSubmit={navigate} className="flex h-12 items-center rounded-xl border border-border bg-background px-3 shadow-sm focus-within:ring-2 focus-within:ring-ring">
              <Search size={16} aria-hidden className="shrink-0 text-muted-foreground" />
              {addressField}
              <button type="submit" className={button} disabled={!address.trim()} aria-label={t("ide_side_panel.browser.address")}><ArrowRight size={16} /></button>
            </form>
            <div className="mt-4 grid grid-cols-[repeat(auto-fit,minmax(7rem,1fr))] gap-2">
              {browserShortcuts.map((site) => <button key={site.name} type="button" onClick={() => open(site.url)}
                title={site.url} className="flex items-center justify-between gap-2 rounded-lg border border-border/70 bg-background px-3 py-2 text-sm hover:bg-secondary focus-visible:ring-2 focus-visible:ring-ring">
                {site.name}<ArrowUpRight size={14} aria-hidden className="text-muted-foreground" />
              </button>)}
            </div>
          </div>
        </div>}
      {url && <FallbackAnnotationOverlay
        active={annotateMode}
        url={local ? url : state.url || url}
        annotations={annotations}
        activeDraft={activeDraft}
        highlightedId={highlightedId}
        onSelectDraft={setActiveDraft}
        onClear={() => { setAnnotations([]); setActiveDraft(null); syncFallbackToComposer([]); }}
        onExit={() => { setAnnotateMode(false); setActiveDraft(null); }}
      />}
      {url && activeDraft && (
        <div className="pointer-events-auto absolute inset-0 z-25" onPointerDown={() => setActiveDraft(null)}>
          <BrowserAnnotationComposer
            draft={activeDraft}
            nextNumber={annotations.length + 1}
            containerWidth={stage.current?.clientWidth ?? 0}
            containerHeight={stage.current?.clientHeight ?? 0}
            onSave={saveFallbackDraft}
            onDelete={activeDraft.mode === "edit" && activeDraft.annotationId ? () => {
              const id = activeDraft.annotationId!;
              const next = annotations.filter((a) => a.id !== id).map((a, idx) => ({ ...a, number: idx + 1 }));
              setAnnotations(next);
              setActiveDraft(null);
              syncFallbackToComposer(next);
            } : undefined}
            onCancel={() => setActiveDraft(null)}
          />
        </div>
      )}
    </div>
  </section>;
}
