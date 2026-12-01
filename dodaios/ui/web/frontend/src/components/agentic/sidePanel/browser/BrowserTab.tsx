import { useContext, useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, ExternalLink, Globe, RotateCw } from "lucide-react";
import { useT } from "@/i18n";
import { openExternalUrl } from "@/lib/openExternal";
import { BrowserCanvas } from "@/components/society/card/BrowserCanvas";
import { useBrowserView } from "@/components/society/card/useBrowserView";
import { SidePanelOnScreen } from "../sidePanelOnScreen";
import { browserFrameSandbox, isLocalBrowserAddress, readBrowserInput, wordFromBrokenAddress } from "./browserAddress";
import { pageSizeFor, useOnScreen, useSettledSize } from "./browserViewport";
import { useIdeBrowserLinkStore } from "./ideBrowserLinks";

const URL_KEY = "jarvis.agenticIde.browserUrl.v1";
const button = "shrink-0 rounded-md p-1.5 hover:bg-secondary disabled:opacity-40";

function restoredAddress() {
  try {
    return localStorage.getItem(URL_KEY) || "";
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
  const t = useT();
  const [stored] = useState(restoredAddress);
  const oldSearch = wordFromBrokenAddress(stored);
  const [address, setAddress] = useState(oldSearch || stored);
  const [url, setUrl] = useState(oldSearch ? "" : stored);
  const [requested, setRequested] = useState<string | null>(null);
  const restored = useRef(false);
  const claimed = useRef(false);
  const [reloadId, setReloadId] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const local = isLocalBrowserAddress(url);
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
  return <section data-testid="ide-browser-tab" className="flex h-full min-h-0 flex-col">
    <form className="flex h-10 shrink-0 items-center gap-1 border-b border-border/60 px-2"
      onSubmit={(event) => {
        event.preventDefault();
        const entry = readBrowserInput(address);
        if (entry) { input.current?.blur(); open(entry.url); }
      }}>
      {([["back", ArrowLeft, t("topbar.nav_back")], ["forward", ArrowRight, t("topbar.nav_forward")],
        ["reload", RotateCw, t("ide_side_panel.browser.reload")]] as const).map(([op, Icon, label]) =>
        <button key={op} type="button" className={button} aria-label={label} title={label}
          disabled={local ? op !== "reload" : !state.manual} onClick={() => local ? setReloadId((id) => id + 1) : control(op)}>
          <Icon size={15} />
        </button>)}
      <input ref={input} data-testid="ide-browser-address" className="h-7 min-w-0 flex-1 rounded-md border bg-background px-2 text-sm"
        value={address} onChange={(event) => setAddress(event.target.value)} onFocus={(event) => event.target.select()}
        aria-label={t("ide_side_panel.browser.address")} placeholder={t("ide_side_panel.browser.placeholder")}
        autoComplete="off" spellCheck={false} />
      <button type="button" className={button} disabled={!url} aria-label={t("ide_side_panel.browser.open_external")}
        onClick={() => void openExternalUrl(local ? url : state.url || url)}><ExternalLink size={15} /></button>
    </form>
    {!local && state.tabs.length > 1 && <select value={state.target} aria-label={title} onChange={(event) => control("tab", { target: event.target.value })}>
      {state.tabs.map((tab) => <option key={tab.id} value={tab.id}>{tab.url}</option>)}
    </select>}
    {!local && state.dialog && <div role="alert" className="flex items-center gap-2 p-2 text-sm">
      {state.dialog.message}
      <button onClick={() => control("dialog", { accept: true })}>{t("agent_browser.allow")}</button>
      <button onClick={() => control("dialog", { accept: false })}>{t("agent_browser.deny")}</button>
    </div>}
    {!local && state.error && <p role="alert" className="p-2 text-sm">{state.error}</p>}
    <div ref={stage} className="relative min-h-0 flex-1 overflow-hidden">
      {local ? <iframe key={reloadId} src={url} data-testid="ide-browser-frame" title={title}
        className="h-full w-full border-0 bg-white" sandbox={browserFrameSandbox(url)} referrerPolicy="no-referrer" />
        : url ? <div data-testid="ide-browser-live" className="h-full w-full">
          <BrowserCanvas canvas={canvas} control={control} state={state} live scrollOnHover ariaLabel={title} repaint={repaint} />
          {!state.ready && <div role="status" className="absolute inset-0 grid place-items-center bg-background text-sm text-muted-foreground">
            {t("agent_browser.connecting")}
          </div>}
        </div> : <div className="grid h-full place-content-center justify-items-center gap-2 text-sm text-muted-foreground">
          <Globe size={20} />{t("ide_side_panel.browser.empty_title")}
        </div>}
    </div>
  </section>;
}
