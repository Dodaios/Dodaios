import { ArrowLeft, Code2, Download, ExternalLink, FolderOpen, Loader2, RotateCw, Trees } from "lucide-react";
import { type MouseEvent, type ReactNode, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import { OverlayModal } from "@/components/layout/OverlayModal";
import { Button } from "@/components/ui/button";
import { QuickTooltip } from "@/components/ui/tooltip";
import { fill, useT, useUiLanguage } from "@/i18n";
import { hasEmbeddedDesktopBridge } from "@/lib/embeddedDesktop";
import { revealInFolder } from "@/lib/fileActions";
import { openExternalUrl, openSafeHttpUrl } from "@/lib/openExternal";
import { useCanopyDesk } from "./useCanopyDesk";

const INSTALLER = "Canopy-Setup.exe";
const OPEN_THREAD = "society.chat.coding_thread_open";

// Cookies are shared across ports. Keep the extension on a different host
// even for the iframe navigation, where fetch's credentials option is absent.
export function canopyOrigin(hostname: string, port: string): string | null {
  // Loopback aliases on the app's own port may serve the app itself.
  if (port === "7820") return null;
  if (hostname === "127.0.0.1") return "http://localhost:7820";
  if (hostname === "localhost" || hostname === "[::1]") return "http://127.0.0.1:7820";
  return null;
}

type Ready = { installed: boolean; version: string };
type Status = "checking" | "offline" | "unreachable" | "handoff" | Ready;

// A local browser origin may be outside the station's embedding allowlist.
// Distinguish that transport failure from a response from an unknown app.
class CanopyUnreachable extends Error {}

function browserTab(url: string) {
  return {
    href: url,
    target: "_blank",
    rel: "noopener noreferrer",
    referrerPolicy: "no-referrer" as const,
    onClick(event: MouseEvent<HTMLAnchorElement>) {
      // Keep the click in this browser even when the server has a desktop
      // of its own. The app-wide handler owns only unhandled links.
      event.preventDefault();
      openSafeHttpUrl(url);
    },
  };
}

async function checkCanopy(origin: string, signal: AbortSignal, path: "/ready" | "/join-ready" = "/ready"): Promise<Ready> {
  const response = await fetch(origin + path, {
    cache: "no-store",
    credentials: "omit",
    redirect: "error",
    referrerPolicy: "no-referrer",
    signal,
  }).catch(() => { throw new CanopyUnreachable(); });
  if (path === "/join-ready" && response.status === 404) throw new CanopyUnreachable();
  if (!response.ok) throw new Error("Canopy is unavailable");
  const data = await response.json();
  if (
    data?.app !== "dodaios-canopy" ||
    typeof data.installed !== "boolean" ||
    typeof data.version !== "string" ||
    !/^[a-z0-9][a-z0-9.+_-]{0,63}$/i.test(data.version)
  ) throw new Error("Unexpected Canopy response");
  return { installed: data.installed, version: data.version };
}

// Only the station's fixed desktop and development ports may embed the player.
// Temporary previews use the identity-only route without a rejected frame probe.
const FRAME_PORTS = new Set(["47821", "47822", "47921", "5173", "5174"]);

async function probe(origin: string, signal: AbortSignal, detachedBrowser: boolean): Promise<Status> {
  const { protocol, hostname, port } = window.location;
  const review = detachedBrowser && !window.opener && window.top === window &&
    protocol === "http:" && hostname === "127.0.0.1" && Number(port) >= 1024 &&
    !FRAME_PORTS.has(port) && document.querySelector("meta#preview-identity");
  if (!review) return checkCanopy(origin, signal);
  const station = await checkCanopy(origin, signal, "/join-ready");
  return station.installed ? "handoff" : "unreachable";
}

type SaveStatus = "idle" | "saving" | "saved" | "legacy" | "manual" | "save_failed" | "reveal_failed";

async function saveInstaller(signal: AbortSignal): Promise<SaveStatus> {
  const response = await fetch("/api/downloads/canopy", {
    method: "POST",
    mode: "same-origin",
    credentials: "same-origin",
    cache: "no-store",
    redirect: "error",
    signal,
  });
  const data = await response.json().catch(() => null);
  if (signal.aborted) return "idle";
  if (!response.ok) {
    // Older desktop processes cannot verify installer bytes. Do not select
    // an executable in Downloads based on its name alone.
    const missing = (response.status === 404 && data?.detail === "Not Found") ||
      (response.status === 405 && data?.detail === "Method Not Allowed");
    return missing ? "legacy" : "save_failed";
  }
  const path = data?.saved_path;
  if (typeof path !== "string" || !/^[A-Za-z]:\\/.test(path) ||
      !/\\Canopy-Setup(?:-[1-9]\d*)?\.exe$/.test(path) || path.split("\\").includes("..")) {
    return "save_failed";
  }
  return await revealInFolder(path) ? "saved" : "reveal_failed";
}

function CanopyUnavailable({ retry, retryDisabled, windows, launcher, action, notice, separate, here }: {
  here: boolean;
  retry?: () => void;
  retryDisabled: boolean;
  windows: boolean;
  launcher: string | null;
  action: ReactNode;
  notice: ReactNode;
  separate: string | null;
}) {
  const t = useT();
  const instructions = launcher ? fill(t("sidebar.canopy.unix"), { launcher }) : action ? t("sidebar.canopy.desktop") : windows
    ? fill(t("sidebar.canopy.windows"), { installer: INSTALLER })
    : t("sidebar.canopy.offline");

  return (
    <div className="flex min-h-0 flex-1 overflow-y-auto p-6">
      <div className="m-auto flex max-w-sm flex-col items-center gap-3 text-center">
        <Trees aria-hidden className="h-9 w-9 text-muted-foreground" strokeWidth={1.5} />
        <h2 className="text-title font-semibold">{t("sidebar.canopy.tip")}</h2>
        <p role="status" className="text-reading text-muted-foreground">
          {here ? t("sidebar.canopy.continue_hint") : separate ? t("sidebar.canopy.separate")
            : retry ? instructions : t("sidebar.canopy.local_only")}
        </p>
        {retry && (
          <div className="mt-2 flex flex-wrap justify-center gap-2">
            {action}
            {separate && here ? (
              <Button asChild>
                <a href={separate} target="_self" rel="noreferrer" referrerPolicy="no-referrer"
                  onClick={(event) => event.stopPropagation()}>
                  <Trees aria-hidden />
                  {t("sidebar.canopy.continue")}
                </a>
              </Button>
            ) : separate && (
              <Button asChild>
                <a {...browserTab(separate)}>
                  <ExternalLink aria-hidden />
                  {t("sidebar.canopy.browser")}
                </a>
              </Button>
            )}
            <Button type="button" variant={action || separate ? "ghost" : "default"} disabled={retryDisabled} onClick={retry}>
              <RotateCw aria-hidden />
              {t("common.retry")}
            </Button>
          </div>
        )}
        {notice}
      </div>
    </div>
  );
}

/** The optional extension owns installation and launch. Only a click mounts it. */
export default function CanopyDialog({ onClose, detached = false }: { onClose: () => void; detached?: boolean }) {
  const t = useT();
  const lang = useUiLanguage();
  const origin = canopyOrigin(window.location.hostname, window.location.port);
  const windows = /Windows|Win32|Win64/i.test(`${navigator.platform} ${navigator.userAgent}`);
  const embedded = hasEmbeddedDesktopBridge();
  const native = Boolean(origin && windows && embedded);
  const launcher = origin && embedded && !windows
    ? /Macintosh|MacIntel|Mac OS X/i.test(`${navigator.platform} ${navigator.userAgent}`)
      ? "Canopy.app" : "Canopy/Canopy"
    : null;
  const [packageState, setPackageState] = useState<"idle" | "choosing" | "shown" | "incomplete" | "unavailable">("idle");
  const [status, setStatus] = useState<Status>("checking");
  const [showAddress, setShowAddress] = useState(false);
  const [saveStatus, setSaveStatus] = useState<SaveStatus>("idle");
  const [launch, setLaunch] = useState<"idle" | "starting" | "failed">("idle");
  const pending = useRef<AbortController | null>(null);
  const firstProbe = useRef(true);
  const arrival = useRef<HTMLAnchorElement>(null);

  useEffect(() => () => pending.current?.abort(), []);

  const startInstalled = useCallback(async () => {
    if (!native || !origin || pending.current || (status !== "offline" && status !== "unreachable")) return;
    const request = new AbortController();
    pending.current = request;
    setLaunch("starting");
    setSaveStatus("idle");
    const timeout = window.setTimeout(() => {
      request.abort();
      setLaunch("failed");
    }, 18000);
    try {
      const reply = await fetch("/api/downloads/canopy/start", {
        method: "POST",
        mode: "same-origin",
        credentials: "same-origin",
        cache: "no-store",
        redirect: "error",
        signal: request.signal,
      });
      if (!reply.ok || (await reply.json())?.started !== true) throw new Error("Launch unavailable");
      // The launcher needs a moment to unpack. Never use a URL from a response
      // and never send a second start request on slow machines.
      while (!request.signal.aborted) {
        try {
          const state = await checkCanopy(origin, request.signal);
          if (!request.signal.aborted) {
            setStatus(state);
            setLaunch("idle");
          }
          return;
        } catch {
          if (request.signal.aborted) return;
          await new Promise<void>((resolve) => window.setTimeout(resolve, 450));
        }
      }
    } catch {
      // The installed station may be absent, outdated or from a different release.
      if (!request.signal.aborted) setLaunch("failed");
    } finally {
      window.clearTimeout(timeout);
      pending.current = null;
    }
  }, [native, origin, status]);

  useLayoutEffect(() => {
    if (!firstProbe.current || status === "checking") return;
    firstProbe.current = false;
    // Only the detached desktop window may wake the pinned installation.
    // An unexpected response or a later retry is never a launch request.
    if (detached && native && status === "unreachable") void startInstalled();
  }, [detached, native, status, startInstalled]);

  async function choosePackage() {
    if (!launcher || pending.current) return;
    const request = new AbortController();
    pending.current = request;
    setPackageState("choosing");
    try {
      const reply = await fetch("/api/downloads/canopy/package", {
        method: "POST", mode: "same-origin", credentials: "same-origin", redirect: "error",
        signal: request.signal,
      });
      const result = reply.ok && (await reply.json())?.result;
      if (!request.signal.aborted) {
        setPackageState(result === "shown" || result === "incomplete" ? result
          : result === "cancelled" ? "idle" : "unavailable");
      }
    } catch {
      if (!request.signal.aborted) setPackageState("unavailable");
    } finally {
      pending.current = null;
    }
  }

  async function save() {
    if (!native || pending.current) return;
    const request = new AbortController();
    pending.current = request;
    setSaveStatus("saving");
    setLaunch("idle");
    try {
      let result = await saveInstaller(request.signal);
      if (!request.signal.aborted && result === "legacy" && url) {
        const opened = await openExternalUrl(url + "#setupLink");
        if (!request.signal.aborted) setShowAddress(!opened);
        result = "manual";
      }
      if (!request.signal.aborted) setSaveStatus(result);
    } catch {
      // Transport failures are local to the save action. Keep the player open.
      if (!request.signal.aborted) setSaveStatus("save_failed");
    } finally {
      pending.current = null;
    }
  }

  useEffect(() => {
    if (!origin || status !== "checking") return;
    const request = new AbortController();
    const timeout = window.setTimeout(() => {
      request.abort();
      setStatus("offline");
    }, 3000);
    probe(origin, request.signal, detached && !embedded).then(
      (ready) => { if (!request.signal.aborted) setStatus(ready); },
      (error: unknown) => {
        if (!request.signal.aborted) {
          setStatus(error instanceof CanopyUnreachable ? "unreachable" : "offline");
        }
      },
    );
    return () => {
      window.clearTimeout(timeout);
      request.abort();
    };
  }, [origin, status, detached, embedded]);

  const ready = typeof status === "object" ? status : null;
  const url = ready && origin ? `${origin}/?lang=${lang}` : null;
  const frameUrl = url && `${url}${native ? "&host=desktop" : ""}${ready?.installed ? "&join=1" : ""}`;
  // Only verified installations receive a join request. All destinations
  // are fixed loopback URLs, independent of any address in the response.
  const handoff = status === "handoff";
  const separate = (status === "unreachable" || handoff) && origin && !embedded
    ? `${origin}/?lang=${encodeURIComponent(lang)}${handoff ? "&join=1" : ""}` : null;
  useEffect(() => {
    if (!handoff) return;
    arrival.current?.click();
    // Keep an explicit retry path if browser policy prevented navigation.
    const timer = window.setTimeout(() => setStatus("unreachable"), 3000);
    return () => window.clearTimeout(timer);
  }, [handoff]);
  const desk = useCanopyDesk(origin, frameUrl, detached);
  const threadLabel = desk.resolve || desk.openInHost ? t(OPEN_THREAD) : "";
  const title = t("sidebar.canopy.title");
  const browser = t("sidebar.canopy.browser");
  const busy = packageState === "choosing" || saveStatus === "saving" || launch === "starting";
  const revealed = saveStatus === "saved";
  const saveLabel = revealed ? t("sidebar.canopy.reveal") : t("sidebar.canopy.save");
  const action = launcher ? (
    <Button type="button" disabled={busy} onClick={choosePackage}>
      <FolderOpen aria-hidden />{t("sidebar.canopy.package")}
    </Button>
  ) : native && (
    <>
      {!ready && (
        <Button type="button" disabled={busy} onClick={startInstalled} aria-busy={launch === "starting"}>
          {launch === "starting" ? <Loader2 aria-hidden className="motion-safe:animate-spin" /> :
            <Trees aria-hidden />}
          {t(launch === "starting" ? "sidebar.canopy.starting" : "sidebar.canopy.start")}
        </Button>
      )}
      <Button
        type="button"
        size={ready ? "sm" : "default"}
        variant="outline"
        aria-label={saveLabel}
        title={saveLabel}
        aria-busy={saveStatus === "saving"}
        disabled={busy}
        onClick={save}
      >
        {saveStatus === "saving" ? <Loader2 aria-hidden className="motion-safe:animate-spin" /> :
          revealed ? <FolderOpen aria-hidden /> : <Download aria-hidden />}
        <span className={ready ? "hidden md:inline" : undefined}>{saveLabel}</span>
      </Button>
    </>
  );
  const failure = launch === "failed" && !ready ? t("sidebar.canopy.start_failed")
    : saveStatus === "save_failed" || saveStatus === "legacy" ? t("sidebar.canopy.save_failed")
    : saveStatus === "reveal_failed" ? t("sidebar.canopy.reveal_failed") : null;
  const notice = (failure || saveStatus === "saved" || saveStatus === "manual") && (
    <p role={failure ? "alert" : "status"} className="px-5 py-2 text-sm">
      {failure || t(saveStatus === "manual" ? "sidebar.canopy.manual" : "sidebar.canopy.saved")}
    </p>
  );

  const actions = ready && url && (
        <div className="mr-2 flex items-center gap-3">
          {threadLabel && threadLabel !== OPEN_THREAD && (
            <Button
              type="button"
              size="sm"
              variant="secondary"
              aria-label={threadLabel}
              onClick={() => {
                if (desk.openInHost) {
                  desk.openInHost();
                  return;
                }
                const id = desk.resolve?.();
                if (!id) return;
                openCodingThread(id);
                onClose();
              }}
            >
              <Code2 aria-hidden />
              <span className="hidden sm:inline">{threadLabel}</span>
            </Button>
          )}
          {native && action}
          <span className="hidden text-xs text-muted-foreground sm:inline">{ready.version}</span>
          <QuickTooltip content={t("common.retry")} side="bottom" className="flex">
            <Button
              type="button"
              size="icon"
              variant="ghost"
              className="h-7 w-7 text-muted-foreground"
              aria-label={t("common.retry")}
              disabled={busy}
              onClick={() => {
                setSaveStatus("idle");
                setShowAddress(false);
                setStatus("checking");
              }}
            >
              <RotateCw aria-hidden />
            </Button>
          </QuickTooltip>
          <QuickTooltip content={browser} side="bottom" className="flex">
            <Button
              type="button"
              size="icon"
              variant="ghost"
              className="h-7 w-7 text-muted-foreground"
              aria-label={browser}
              asChild={!embedded}
              onClick={embedded ? async () => setShowAddress(!(await openExternalUrl(url))) : undefined}
            >
              {embedded ? <ExternalLink aria-hidden /> : (
                <a {...browserTab(url)}><ExternalLink aria-hidden /></a>
              )}
            </Button>
          </QuickTooltip>
        </div>
      );
  const body = ready && frameUrl ? (
        <>
          {notice}
          {showAddress && <p role="status" className="select-text px-5 py-2 text-sm">{url}</p>}
          <iframe
            key={frameUrl}
            ref={desk.frame}
            title={ready.installed ? title : t("sidebar.canopy.install")}
            src={frameUrl}
            sandbox={native ? "allow-scripts allow-same-origin allow-pointer-lock"
              : "allow-scripts allow-same-origin allow-pointer-lock allow-downloads"}
            allowFullScreen
            referrerPolicy="no-referrer"
            className="min-h-0 w-full flex-1 border-0"
          />
        </>
      ) : origin && (status === "checking" || handoff || (detached && launch === "starting")) ? (
        <div role="status" className="flex flex-1 items-center justify-center gap-2 text-sm text-muted-foreground">
          {handoff && separate && (
            <a hidden ref={arrival} href={separate} target="_self" rel="noreferrer" referrerPolicy="no-referrer"
              onClick={(event) => event.stopPropagation()}>{t("sidebar.canopy.continue")}</a>
          )}
          <Loader2 aria-hidden className="h-4 w-4 motion-safe:animate-spin" />
          {t(launch === "starting" ? "sidebar.canopy.starting" : "common.loading")}
        </div>
      ) : (
        <CanopyUnavailable
          windows={windows}
          launcher={launcher}
          action={action}
          notice={launcher && packageState !== "idle" && packageState !== "choosing" ? (
            <p role={packageState === "shown" ? "status" : "alert"} className="text-sm">
              {fill(t(`sidebar.canopy.${packageState}`), { launcher })}
            </p>
          ) : notice}
          separate={separate}
          here={Boolean(detached && separate)}
          retryDisabled={busy}
          retry={origin ? () => {
            if (launch === "starting") return;
            setLaunch("idle");
            setPackageState("idle");
            setStatus("checking");
          } : undefined}
        />
      );
  if (detached) {
    return (
      <main
        data-testid="canopy-window"
        data-own-wheel-zoom=""
        aria-label={title}
        className="fixed inset-0 flex min-h-0 flex-col overflow-hidden bg-background text-foreground"
      >
        <header className="flex h-11 shrink-0 items-center gap-2 border-b border-border bg-popover px-4">
          <Button type="button" size="sm" variant="ghost" onClick={onClose}
            aria-label={t("sidebar.canopy.back")} className="shrink-0">
            <ArrowLeft aria-hidden /><span className="hidden sm:inline">{t("sidebar.canopy.back")}</span>
          </Button>
          <Trees aria-hidden className="h-4 w-4 shrink-0 text-muted-foreground" />
          <h1 className="mr-auto truncate text-sm font-medium">{title}</h1>
          {actions}
        </header>
        {body}
      </main>
    );
  }
  return (
    <OverlayModal
      title={title}
      onClose={onClose}
      testId="canopy-dialog"
      openerSelector='[data-testid="sidebar-canopy"]'
      dataAttributes={{ "data-hides-native-browser": "", "data-own-wheel-zoom": "" }}
      className="h-full w-full sm:w-full"
      headerActions={actions}
    >
      {body}
    </OverlayModal>
  );
}
