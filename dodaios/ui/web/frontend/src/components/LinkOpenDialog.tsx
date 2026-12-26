import { useEffect, useState, type ReactNode } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { ExternalLink, Globe } from "lucide-react";
import { fill, useT } from "@/i18n";
import { getElectronDesktopBridge } from "@/lib/electronBrowser";
import { cn } from "@/lib/utils";
import {
  cancelLinkChoice,
  chooseLinkOpening,
  useLinkChoiceStore,
} from "@/components/agentic/sidePanel/browser/ideBrowserLinks";

let browserName: Promise<string> | null = null;

/** The default browser's name from the desktop shell, asked once per window. */
function defaultBrowserName(): Promise<string> {
  const ask = getElectronDesktopBridge()?.defaultBrowserName;
  if (!ask) return Promise.resolve("");
  browserName ??= ask().then(
    (name) => (typeof name === "string" ? name.trim() : ""),
    (error: unknown) => {
      console.warn("Default browser name unavailable:", error);
      return "";
    },
  );
  return browserName;
}

function useDefaultBrowserName(): string {
  const [name, setName] = useState("");
  useEffect(() => {
    let live = true;
    void defaultBrowserName().then((next) => { if (live) setName(next); });
    return () => { live = false; };
  }, []);
  return name;
}

function splitAddress(url: string): { host: string; rest: string } {
  try {
    const parsed = new URL(url);
    return { host: parsed.host, rest: `${parsed.pathname === "/" ? "" : parsed.pathname}${parsed.search}${parsed.hash}` };
  } catch {
    return { host: url, rest: "" };
  }
}

function Choice({ checked, onSelect, onOpen, icon, title, hint, testId }: {
  checked: boolean;
  onSelect: () => void;
  onOpen: () => void;
  icon: ReactNode;
  title: string;
  hint: string;
  testId: string;
}) {
  return (
    <label data-testid={testId} onDoubleClick={onOpen}
      className={cn(
        "flex cursor-pointer items-center gap-4 rounded-xl border px-4 py-3.5 transition-colors",
        "has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
        checked ? "border-primary bg-primary/5" : "border-border hover:bg-muted/40",
      )}>
      <input type="radio" name="link-opening" className="sr-only" checked={checked} onChange={onSelect} />
      <span aria-hidden className={cn(
        "flex h-5 w-5 shrink-0 items-center justify-center rounded-full border-2",
        checked ? "border-primary bg-primary" : "border-muted-foreground/50",
      )}>
        {checked && <span className="h-2 w-2 rounded-full bg-primary-foreground" />}
      </span>
      <span aria-hidden className="shrink-0 text-foreground [&>svg]:h-5 [&>svg]:w-5">{icon}</span>
      <span className="min-w-0">
        <span className="block text-sm font-semibold text-foreground">{title}</span>
        <span className="mt-0.5 block text-sm leading-snug text-muted-foreground">{hint}</span>
      </span>
    </label>
  );
}

/**
 * Asks where a clicked web link opens: in the app's own browser beside the
 * chat, or in the person's default browser. "Always open links this way"
 * keeps the answer; Settings, App settings changes it again.
 */
export function LinkOpenDialog() {
  const t = useT();
  const url = useLinkChoiceStore((state) => state.asking?.url ?? "");
  const browser = useDefaultBrowserName();
  const [where, setWhere] = useState<"app" | "browser">("app");
  const [remember, setRemember] = useState(false);
  const { host, rest } = splitAddress(url);
  const open = (choice: "app" | "browser" = where) => chooseLinkOpening(choice, remember);

  return (
    <Dialog.Root open={url !== ""} onOpenChange={(next) => { if (!next) cancelLinkChoice(); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[80] bg-background/70 backdrop-blur-sm data-[state=open]:animate-in data-[state=open]:fade-in-0" />
        <Dialog.Content data-testid="link-open-dialog"
          className="fixed left-1/2 top-1/2 z-[90] w-[min(460px,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-border bg-popover p-6 text-popover-foreground shadow-2xl data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95">
          <form onSubmit={(event) => { event.preventDefault(); open(); }}>
            <Dialog.Title className="text-lg font-semibold">{t("settings_view.links.dialog_title")}</Dialog.Title>
            <Dialog.Description className="mt-1 text-sm text-muted-foreground">
              {t("settings_view.links.dialog_description")}
            </Dialog.Description>
            <p data-testid="link-open-address" title={url}
              className="mt-4 truncate rounded-lg bg-muted/50 px-3 py-2 font-mono text-xs">
              <span className="text-foreground">{host}</span>
              <span className="text-muted-foreground">{rest}</span>
            </p>
            <div role="radiogroup" aria-label={t("settings_view.links.title")} className="mt-4 space-y-3">
              <Choice testId="link-open-app" checked={where === "app"} onSelect={() => setWhere("app")} onOpen={() => open("app")}
                icon={<Globe />} title={t("settings_view.links.in_app")} hint={t("settings_view.links.in_app_hint")} />
              <Choice testId="link-open-browser" checked={where === "browser"} onSelect={() => setWhere("browser")} onOpen={() => open("browser")}
                icon={<ExternalLink />}
                title={fill(t("settings_view.links.in_browser"), { browser: browser || t("settings_view.links.your_browser") })}
                hint={t("settings_view.links.in_browser_hint")} />
            </div>
            <label className="mt-4 flex cursor-pointer items-start gap-2.5 text-sm">
              <input type="checkbox" data-testid="link-open-remember" checked={remember}
                onChange={(event) => setRemember(event.target.checked)} className="mt-0.5 h-4 w-4 accent-primary" />
              <span>
                <span className="block font-medium">{t("settings_view.links.remember")}</span>
                <span className="block text-muted-foreground">
                  {fill(t("settings_view.links.remember_hint"), { section: t("settings_view.app_settings_group_title") })}
                </span>
              </span>
            </label>
            <div className="mt-6 flex justify-end gap-2">
              <Dialog.Close asChild>
                <button type="button"
                  className="rounded-lg border border-border px-4 py-2 text-sm font-medium hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                  {t("settings_view.links.cancel")}
                </button>
              </Dialog.Close>
              <button type="submit" data-testid="link-open-confirm"
                className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-popover">
                {t("settings_view.links.open")}
              </button>
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
