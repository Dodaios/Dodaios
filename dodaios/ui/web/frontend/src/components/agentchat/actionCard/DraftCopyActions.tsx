import { useEffect, useState } from "react";
import { Check, Copy } from "lucide-react";
import { useT } from "@/i18n";
import { robustCopy } from "@/lib/clipboard";
import type { PreviewClass } from "./approvalInfo";

/** Keep recipients and reply quotes off the clipboard. Shares and invitations
 * can have details even when they have no message body. */
export function DraftCopyActions({ kind, values, body, onError }: {
  kind: PreviewClass;
  values: Record<string, string>;
  body: string;
  onError: (message: string | null) => void;
}) {
  const t = useT();
  const [copied, setCopied] = useState<"heading" | "body" | null>(null);
  const [busy, setBusy] = useState(false);
  const heading = kind === "mail" ? values.subject : values.title;
  const details = kind === "calendar" ? [values.start, values.end, values.location]
    : kind === "share" ? [values.file, values.role] : [];
  const text = [...details, body].filter(Boolean).join("\n");

  useEffect(() => setCopied(null), [heading, text]);
  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(null), 1800);
    return () => window.clearTimeout(timer);
  }, [copied]);

  async function copy(part: "heading" | "body", value: string) {
    setBusy(true);
    setCopied(null);
    onError(null);
    try {
      if (await robustCopy(value)) setCopied(part);
      else onError(t("edit_menu.copy_failed"));
    } catch {
      onError(t("edit_menu.copy_failed"));
    } finally {
      setBusy(false);
    }
  }

  const content = (part: "heading" | "body", label: string) => {
    const Icon = copied === part ? Check : Copy;
    return <><Icon aria-hidden className="h-3.5 w-3.5" />
      <span aria-live="polite">{copied === part ? t("draft_card.copy.copied") : label}</span></>;
  };
  return <div className="draft-card-actions draft-card-copy">
    {heading !== undefined && <button type="button" className="draft-card-discard"
      disabled={busy || !heading.trim()} onClick={() => void copy("heading", heading)}>
      {content("heading", kind === "mail" ? t("draft_card.copy.subject") : t("draft_card.copy.title"))}
    </button>}
    <div className="draft-card-split">
      <button type="button" className="draft-card-send-main" disabled={busy || !text.trim()}
        onClick={() => void copy("body", text)}>
        {content("body", details.some(Boolean) ? t("draft_card.copy.details") : t("draft_card.copy.text"))}
      </button>
    </div>
  </div>;
}
