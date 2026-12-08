import { useState } from "react";
import { Check, Copy } from "lucide-react";
import { translate } from "@/i18n";
import { robustCopy } from "@/lib/clipboard";

// A read-only URL field + Copy button. The manual fallback for every "open a
// page in your browser" step: when the auto-open didn't reach a browser (the
// embedded desktop shell drops window.open, or a popup blocker ate it), the
// user can copy the exact link and paste it into their browser by hand. Uses
// robustCopy so the copy is reliable inside WebView2.
export function CopyableUrl({ url, hint }: { url: string; hint?: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    if (await robustCopy(url)) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1400);
    }
  };
  return (
    <div className="w-full text-left">
      <div className="flex items-stretch gap-2">
        <input
          type="text"
          readOnly
          value={url}
          onFocus={(e) => e.currentTarget.select()}
          aria-label={translate("plugins_view.authorization_link")}
          className="min-w-0 flex-1 rounded-md border border-border bg-background px-2.5 py-1.5 font-mono text-micro text-muted-foreground focus:border-border-strong focus:outline-none"
        />
        <button
          type="button"
          onClick={copy}
          className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-border bg-card px-3 text-micro font-medium text-foreground transition-colors hover:border-border-strong hover:text-foreground-strong"
          title={translate("plugins_view.copy_link")}
        >
          {copied ? <Check className="h-3 w-3 text-muted-foreground" /> : <Copy className="h-3 w-3" />}
          {translate(copied ? "plugins_view.copied" : "plugins_view.copy")}
        </button>
      </div>
      {hint && (
        <p className="mt-1.5 text-micro text-muted-foreground">{hint}</p>
      )}
    </div>
  );
}
