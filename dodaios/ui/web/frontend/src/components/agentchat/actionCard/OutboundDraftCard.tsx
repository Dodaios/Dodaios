import { BrandedSelect } from "@/components/ui/select";
import { memo, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import {
  Calendar,
  ChevronDown,
  CircleAlert,
  ExternalLink,
  FileEdit,
  Globe,
  Loader2,
  Mail,
  MessageSquare,
  Paperclip,
  Phone,
  Share2,
  Undo2,
} from "lucide-react";
import { fill, useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { resolveAgentChatDraft, type DraftAction, type DraftResolveResponse } from "@/lib/agentChatDraftApi";
import type { AgentChatEvent } from "@/lib/agentChatApi";
import { useAgentChat } from "../AgentChatStoreContext";
import type { ApprovalState, DraftState, ToolBlock } from "../reduce";
import { receiverText, type ApprovalCardInfo, type ApprovalEdits, type ApprovalPreview, type OutboundCheck, type PreviewClass, type PreviewField } from "./approvalInfo";
import type { ApprovalDecide } from "./ApprovalActionCard";
import { ApprovalPreviewView, EditedSummary } from "./ApprovalPreviewView";
import { DraftCopyActions } from "./DraftCopyActions";
import { claimKeyboardTarget, TARGET_PRIORITY } from "./keyboardTarget";
import "./OutboundDraftCard.css";

type T = (key: string) => string;

interface DraftCardData {
  id: string;
  preview: ApprovalPreview;
  summary: string;
  decision: string | null;
  deferred?: boolean;
  edited?: ApprovalEdits;
  checks?: OutboundCheck[];
  hardLimit?: string;
  url?: string;
  testIdOpen: string;
  testIdSettled: string;
}

/**
 * Inline editable outbound draft card for both live tool approvals and
 * standalone `jarvis-draft` cards. Local drafts share the editor but never
 * receive a submit handler or register approval shortcuts.
 */
export const OutboundDraftCard = memo(function OutboundDraftCard({
  approval,
  info,
  block,
  onDecide,
  standalone,
  copyOnly,
  onResolveDraft,
}: {
  approval?: ApprovalState;
  info?: ApprovalCardInfo;
  block?: ToolBlock;
  onDecide?: ApprovalDecide;
  standalone?: DraftState;
  /** IDE timelines can also display historical drafts without a capability flag. */
  copyOnly?: boolean;
  onResolveDraft?: (draftId: string, action: DraftAction, edits?: Record<string, string>) => Promise<DraftResolveResponse>;
}) {
  const surface = useAgentChat((s) => s.surface);
  const local = Boolean(standalone && (
    copyOnly || standalone.copyOnly || surface === "agent" || surface === "side"
  ));
  const activeSessionId = useAgentChat((s) => local ? null : s.activeSessionId);
  const ingest = useAgentChat((s) => s.ingest);
  const data: DraftCardData | null = useMemo(() => {
    if (standalone) {
      return {
        id: standalone.draftId,
        preview: standalone.preview,
        summary: standalone.summary,
        decision: standalone.decision,
        edited: standalone.edited,
        checks: standalone.checks,
        hardLimit: standalone.hardLimit,
        url: standalone.url,
        testIdOpen: "outbound-draft-card",
        testIdSettled: "outbound-draft-settled",
      };
    }
    if (approval && info?.preview) {
      const outputUrl = extractOutputUrl(block?.output);
      return {
        id: approval.approvalId,
        preview: info.preview,
        summary: approval.summary,
        decision: approval.decision,
        deferred: approval.deferred,
        edited: approval.edited,
        checks: info.checks,
        hardLimit: info.hardLimit,
        url: outputUrl,
        testIdOpen: "thread-approval",
        testIdSettled: "approval-outcome",
      };
    }
    return null;
  }, [standalone, approval, info, block?.output]);

  if (!data) return null;
  if (data.decision !== null) {
    return <SettledDraftCard data={data} />;
  }

  const canAct = Boolean((standalone && (onResolveDraft || activeSessionId)) || onDecide);
  const submit = async (action: DraftAction, edits: Record<string, string>) => {
    const hasEdits = Object.keys(edits).length > 0;
    if (standalone) {
      const res = onResolveDraft
        ? await onResolveDraft(standalone.draftId, action, hasEdits ? edits : undefined)
        : await resolveAgentChatDraft(activeSessionId!, standalone.draftId, action, hasEdits ? edits : undefined);
      ingest({
        seq: 0,
        ts_ms: Date.now(),
        kind: "draft_resolved",
        payload: {
          draft_id: standalone.draftId,
          decision: res.decision,
          ...(res.url ? { url: res.url } : {}),
        },
      } as AgentChatEvent);
      return;
    }
    if (!onDecide || !approval) return;
    if (action === "discard") {
      await onDecide(approval.approvalId, "deny");
      return;
    }
    const decision = action === "save_draft" ? "save_draft" : "allow";
    if (hasEdits) {
      await onDecide(approval.approvalId, decision, undefined, undefined, edits);
    } else {
      await onDecide(approval.approvalId, decision);
    }
  };

  return <OpenDraftCard key={data.id} data={data} canAct={canAct} onSubmit={local ? undefined : submit} />;
});

function extractOutputUrl(output: string | null | undefined): string | undefined {
  if (!output) return undefined;
  try {
    const parsed = JSON.parse(output) as Record<string, unknown>;
    return typeof parsed?.url === "string" && parsed.url ? parsed.url : undefined;
  } catch {
    return undefined;
  }
}

function fieldByKey(preview: ApprovalPreview, key: string): PreviewField | undefined {
  return preview.fields.find((f) => f.key === key);
}

function initialValuesOf(preview: ApprovalPreview, t: T): Record<string, string> {
  const out: Record<string, string> = {};
  for (const field of preview.fields) {
    out[field.key] = field.value || field.items.map((i) => receiverText(i.text, t)).join(", ");
  }
  if (preview.cls === "mail") {
    if (!("to" in out)) out.to = "";
    if (!("cc" in out)) out.cc = "";
    if (!("bcc" in out)) out.bcc = "";
    if (!("subject" in out)) out.subject = "";
    if (!("body" in out)) out.body = "";
    if (!("from" in out) && preview.draft?.senders?.length) {
      out.from = preview.draft.senders[0].address;
    }
  }
  return out;
}

function collectEdits(
  preview: ApprovalPreview,
  initial: Record<string, string>,
  values: Record<string, string>,
): Record<string, string> {
  const out: Record<string, string> = {};
  const editableKeys = new Set(preview.fields.filter((f) => f.editable).map((f) => f.key));
  if (preview.cls === "mail" && preview.draft?.isDraft) {
    for (const key of ["from", "to", "cc", "bcc", "subject", "body"]) editableKeys.add(key);
  }
  for (const key of editableKeys) {
    const now = values[key];
    const was = initial[key] ?? "";
    if (now !== undefined && now !== was) out[key] = now;
  }
  return out;
}

function kindIcon(cls: PreviewClass): ReactNode {
  switch (cls) {
    case "mail":
      return <Mail aria-hidden />;
    case "message":
      return <MessageSquare aria-hidden />;
    case "social":
      return <Globe aria-hidden />;
    case "calendar":
      return <Calendar aria-hidden />;
    case "share":
      return <Share2 aria-hidden />;
    case "call":
      return <Phone aria-hidden />;
    default:
      return <Mail aria-hidden />;
  }
}

const CHANNEL_LABELS: Record<string, string> = {
  gmail: "Gmail",
  outlook: "Outlook",
  agentmail: "AgentMail",
  slack: "Slack",
  discord: "Discord",
  teams: "Microsoft Teams",
  telegram: "Telegram",
  whatsapp: "WhatsApp",
  x: "X",
  linkedin: "LinkedIn",
  meta: "Meta",
  buffer: "Buffer",
  youtube_studio: "YouTube Studio",
  google_calendar: "Google Calendar",
  cal_com: "Cal.com",
  google_drive: "Google Drive",
  onedrive: "OneDrive",
  dropbox: "Dropbox",
  notion: "Notion",
};

function headerLabel(preview: ApprovalPreview, t: T): string {
  const channel = preview.draft?.channel || "";
  if (preview.cls === "mail") return t("draft_card.kind.mail");
  if (channel && CHANNEL_LABELS[channel]) return CHANNEL_LABELS[channel];
  return t(`draft_card.kind.${preview.cls}`);
}

function primaryActionLabel(cls: PreviewClass, t: T): string {
  switch (cls) {
    case "social":
      return t("draft_card.action.publish");
    case "calendar":
      return t("draft_card.action.invite");
    case "share":
      return t("draft_card.action.share");
    case "call":
      return t("draft_card.action.call");
    default:
      return t("draft_card.action.send");
  }
}

function newItemsInValue(field: PreviewField | undefined, currentValue: string, t: T): string[] {
  if (!field || !field.items.length) return [];
  const lower = currentValue.toLowerCase();
  return field.items.filter((i) => i.new).map((i) => receiverText(i.text, t)).filter((name) => lower.includes(name.toLowerCase()));
}

function OpenDraftCard({
  data,
  canAct,
  onSubmit,
}: {
  data: DraftCardData;
  canAct: boolean;
  onSubmit?: (action: DraftAction, edits: Record<string, string>) => Promise<void>;
}) {
  const t = useT();
  const { preview } = data;
  const draft = preview.draft;
  const initial = useMemo(() => initialValuesOf(preview, t), [preview, t]);
  const [values, setValues] = useState<Record<string, string>>(initial);
  const [showBcc, setShowBcc] = useState(() => Boolean(initial.bcc));
  const [quoteOpen, setQuoteOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [pending, setPending] = useState<DraftAction | null>(null);
  const [error, setError] = useState<string | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const mounted = useRef(true);
  const menuId = useId();

  useEffect(() => () => { mounted.current = false; }, []);

  // Close the split dropdown on outside click.
  useEffect(() => {
    if (!menuOpen) return;
    const onDown = (event: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        setMenuOpen(false);
      }
    };
    window.addEventListener("mousedown", onDown);
    return () => window.removeEventListener("mousedown", onDown);
  }, [menuOpen]);

  const edits = useMemo(() => collectEdits(preview, initial, values), [preview, initial, values]);
  const hasEdits = Object.keys(edits).length > 0;

  const setField = (key: string, next: string) => {
    setValues((prev) => ({ ...prev, [key]: next }));
    if (error) setError(null);
  };

  const run = async (action: DraftAction) => {
    if (!onSubmit || !canAct || pending) return;
    setMenuOpen(false);
    setPending(action);
    setError(null);
    try {
      await onSubmit(action, action === "discard" ? {} : edits);
    } catch (err) {
      if (mounted.current) {
        setError(err instanceof Error && err.message ? err.message : t("action_card.failed"));
      }
    } finally {
      if (mounted.current) setPending(null);
    }
  };

  const canSubmit = Boolean(onSubmit) && canAct;
  const escapeRef = useRef<() => void>(() => {});
  escapeRef.current = () => {
    if (menuOpen) setMenuOpen(false);
    else void run("discard");
  };
  useEffect(() => {
    if (!canSubmit) return;
    return claimKeyboardTarget({
      priority: TARGET_PRIORITY.approval,
      element: () => rootRef.current,
      onEscape: () => escapeRef.current(),
    });
  }, [canSubmit]);

  const onBodyKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      event.preventDefault();
      void run("send");
    }
  };

  const disabled = Boolean(onSubmit) && (!canAct || pending !== null);
  const senders = onSubmit ? draft?.senders ?? [] : [];
  // What lies deeper in the call than an edit reaches is shown as it is.
  const locked = (key: string) => disabled || (Boolean(onSubmit) && fieldByKey(preview, key)?.editable === false);
  const hasFrom = Boolean(fieldByKey(preview, "from") || senders.length > 0);
  const toField = fieldByKey(preview, "to") ?? fieldByKey(preview, "attendees");
  const ccField = fieldByKey(preview, "cc");
  const attachmentsField = fieldByKey(preview, "attachments");
  const bodyKey = preview.cls === "mail"
    ? "body"
    : preview.cls === "calendar"
      ? "description"
      : preview.cls === "call" || preview.cls === "share"
        ? "message"
        : "text";
  const bodyField = fieldByKey(preview, bodyKey);
  const showBody = Boolean(bodyField || preview.cls === "mail" || preview.cls === "message" || preview.cls === "social" || preview.cls === "call");
  const bodyText = values[bodyKey] ?? "";
  const maxChars = draft?.maxChars;
  const overLimit = typeof maxChars === "number" && bodyText.length > maxChars;

  const newTo = newItemsInValue(toField, values[toField?.key ?? "to"] ?? "", t);
  const newCc = newItemsInValue(ccField, values.cc ?? "", t);
  const hasNewBadge = newTo.length > 0 || newCc.length > 0;
  const visibleChecks = (data.checks ?? []).filter(
    (c) => !(c.code === "unknown_recipient" && hasNewBadge),
  );

  const label = headerLabel(preview, t);
  const headingKey = preview.cls === "mail" ? "subject"
    : preview.cls === "calendar" || (preview.cls === "social" && fieldByKey(preview, "title")) ? "title" : null;
  const Heading = onSubmit ? "input" : "textarea";
  const canSaveDraft = Boolean(draft?.canSaveDraft);
  const sendLabel = primaryActionLabel(preview.cls, t);

  return <div className="draft-card-wrap" data-testid={data.testIdOpen} data-card-ref={data.id} data-draft-class={preview.cls}>
    <div ref={rootRef} role="group" aria-label={label} aria-busy={pending !== null || undefined} className="draft-card" data-copy-only={!onSubmit || undefined} data-testid="outbound-draft">
      {/* Header */}
      <div className="draft-card-head">
        <span className="draft-card-head-icon">{kindIcon(preview.cls)}</span>
        <span className="draft-card-head-label">{label}</span>
        {!onSubmit && <span className="draft-card-head-badge">{t("draft_card.copy.preview")}</span>}
        {data.deferred ? <span className="draft-card-head-badge">{t("action_card.preview.deferred")}</span> : null}
      </div>

      {/* Subject / Title headline */}
      {headingKey && (
        <Heading
          rows={onSubmit ? undefined : 2}
          className="draft-card-subject"
          aria-label={t(`action_card.preview.field.${headingKey}`)}
          placeholder={t(`draft_card.placeholder.${headingKey}`)}
          value={values[headingKey] ?? ""}
          disabled={locked(headingKey)}
          onChange={(e) => setField(headingKey, e.target.value)}
          data-testid={`draft-field-${headingKey}`}
        />
      )}

      {/* Metadata rows */}
      <div className="draft-card-meta">
        {/* Von (From) */}
        {hasFrom ? (
          <div className="draft-card-row" data-testid="draft-row-from">
            <label className="draft-card-row-label" htmlFor={`${data.id}-from`}>{t("draft_card.field.from")}</label>
            <div className="draft-card-row-control">
              {senders.length > 0 ? (
                <span className="draft-card-sender-wrap">
                  <BrandedSelect
                    id={`${data.id}-from`}
                    className="draft-card-sender-select"
                    value={values.from || senders[0].address}
                    disabled={disabled}
                    ariaLabel={t("draft_card.field.from")}
                    onValueChange={(address) => setField("from", address)}
                    testId="draft-field-from"
                    options={Array.from(new Set([...senders.map(s => s.address), values.from].filter(Boolean)))
                      .map(address => ({ value: address, label: address }))}
                  />
                </span>
              ) : (
                <input
                  id={`${data.id}-from`}
                  type="text"
                  className="draft-card-inline-input"
                  value={values.from ?? ""}
                  disabled={disabled || !fieldByKey(preview, "from")?.editable}
                  onChange={(e) => setField("from", e.target.value)}
                  data-testid="draft-field-from"
                />
              )}
            </div>
          </div>
        ) : null}

        {/* Share target file */}
        {preview.cls === "share" && fieldByKey(preview, "file") ? (
          <div className="draft-card-row" data-testid="draft-row-file">
            <span className="draft-card-row-label">{t("draft_card.field.file")}</span>
            <div className="draft-card-row-control">
              <span className="draft-card-readonly">{values.file}</span>
            </div>
          </div>
        ) : null}

        {/* To / Attendees */}
        {toField ? (
          <div className="draft-card-row" data-testid={`draft-row-${toField.key}`}>
            <label className="draft-card-row-label" htmlFor={`${data.id}-${toField.key}`}>
              {toField.key === "attendees" ? t("action_card.preview.field.attendees") : t("action_card.preview.field.to")}
            </label>
            <div className="draft-card-row-control">
              <input
                id={`${data.id}-${toField.key}`}
                type="text"
                className="draft-card-inline-input"
                placeholder={preview.cls === "mail" ? "name@example.com" : t("draft_card.placeholder.recipient")}
                value={values[toField.key] ?? ""}
                disabled={locked(toField.key)}
                onChange={(e) => setField(toField.key, e.target.value)}
                data-testid={`draft-field-${toField.key}`}
              />
              {newTo.length > 0 ? (
                <span className="draft-card-new-badge" data-testid="approval-preview-new" title={newTo.join(", ")}>
                  {t("action_card.preview.new_recipient")}
                </span>
              ) : null}
            </div>
          </div>
        ) : null}

        {/* Cc (always shown on mail like the reference screenshot) */}
        {preview.cls === "mail" ? (
          <div className="draft-card-row" data-testid="draft-row-cc">
            <label className="draft-card-row-label" htmlFor={`${data.id}-cc`}>{t("action_card.preview.field.cc")}</label>
            <div className="draft-card-row-control">
              <input
                id={`${data.id}-cc`}
                type="text"
                className="draft-card-inline-input"
                placeholder="name@example.com"
                value={values.cc ?? ""}
                disabled={disabled}
                onChange={(e) => setField("cc", e.target.value)}
                data-testid="draft-field-cc"
              />
              {newCc.length > 0 ? (
                <span className="draft-card-new-badge" data-testid="approval-preview-new" title={newCc.join(", ")}>
                  {t("action_card.preview.new_recipient")}
                </span>
              ) : null}
              {!showBcc ? (
                <button
                  type="button"
                  className="draft-card-bcc-toggle"
                  disabled={disabled}
                  onClick={() => setShowBcc(true)}
                  data-testid="draft-add-bcc"
                >
                  + {t("action_card.preview.field.bcc")}
                </button>
              ) : null}
            </div>
          </div>
        ) : null}

        {/* Bcc (optional on mail) */}
        {preview.cls === "mail" && showBcc ? (
          <div className="draft-card-row" data-testid="draft-row-bcc">
            <label className="draft-card-row-label" htmlFor={`${data.id}-bcc`}>{t("action_card.preview.field.bcc")}</label>
            <div className="draft-card-row-control">
              <input
                id={`${data.id}-bcc`}
                type="text"
                className="draft-card-inline-input"
                placeholder="name@example.com"
                value={values.bcc ?? ""}
                disabled={disabled}
                onChange={(e) => setField("bcc", e.target.value)}
                data-testid="draft-field-bcc"
              />
            </div>
          </div>
        ) : null}

        {/* Calendar Start / End / Location */}
        {preview.cls === "calendar" && fieldByKey(preview, "start") ? (
          <div className="draft-card-row">
            <label className="draft-card-row-label" htmlFor={`${data.id}-start`}>{t("action_card.preview.field.start")}</label>
            <div className="draft-card-row-control">
              <input
                id={`${data.id}-start`}
                type="text"
                className="draft-card-inline-input"
                value={values.start ?? ""}
                disabled={disabled}
                onChange={(e) => setField("start", e.target.value)}
                data-testid="draft-field-start"
              />
            </div>
          </div>
        ) : null}
        {preview.cls === "calendar" && fieldByKey(preview, "end") ? (
          <div className="draft-card-row">
            <label className="draft-card-row-label" htmlFor={`${data.id}-end`}>{t("action_card.preview.field.end")}</label>
            <div className="draft-card-row-control">
              <input
                id={`${data.id}-end`}
                type="text"
                className="draft-card-inline-input"
                value={values.end ?? ""}
                disabled={disabled}
                onChange={(e) => setField("end", e.target.value)}
                data-testid="draft-field-end"
              />
            </div>
          </div>
        ) : null}
        {preview.cls === "calendar" && fieldByKey(preview, "location") ? (
          <div className="draft-card-row">
            <label className="draft-card-row-label" htmlFor={`${data.id}-location`}>{t("action_card.preview.field.location")}</label>
            <div className="draft-card-row-control">
              <input
                id={`${data.id}-location`}
                type="text"
                className="draft-card-inline-input"
                value={values.location ?? ""}
                disabled={disabled}
                onChange={(e) => setField("location", e.target.value)}
                data-testid="draft-field-location"
              />
            </div>
          </div>
        ) : null}

        {/* Share role */}
        {preview.cls === "share" && fieldByKey(preview, "role") ? (
          <div className="draft-card-row">
            <label className="draft-card-row-label" htmlFor={`${data.id}-role`}>{t("draft_card.field.role")}</label>
            <div className="draft-card-row-control">
              <input
                id={`${data.id}-role`}
                type="text"
                className="draft-card-inline-input"
                value={values.role ?? ""}
                disabled={disabled}
                onChange={(e) => setField("role", e.target.value)}
                data-testid="draft-field-role"
              />
            </div>
          </div>
        ) : null}
      </div>

      {/* Reply quote ("Als Antwort auf") */}
      {draft?.replyQuote ? (
        <div className="draft-card-quote" data-testid="draft-reply-quote">
          <p className="draft-card-quote-label">{t("draft_card.reply_to")}</p>
          <blockquote
            className="draft-card-quote-body"
            data-expanded={quoteOpen || undefined}
            onClick={() => setQuoteOpen((v) => !v)}
          >
            {draft.replyQuote}
          </blockquote>
        </div>
      ) : null}

      {/* Inline editable message body */}
      {showBody ? (
        <div className="draft-card-body-wrap">
          <textarea
            className="draft-card-body"
            aria-label={t(`action_card.preview.field.${bodyKey === "message" ? "text" : bodyKey}`)}
            placeholder={t("draft_card.placeholder.body")}
            rows={Math.min(16, Math.max(5, bodyText.split("\n").length + 1))}
            value={bodyText}
            disabled={locked(bodyKey)}
            onChange={(e) => setField(bodyKey, e.target.value)}
            onKeyDown={onSubmit ? onBodyKeyDown : undefined}
            data-testid={`draft-field-${bodyKey}`}
          />
        </div>
      ) : null}

      {/* Attachments */}
      {attachmentsField?.items.length ? (
        <div className="draft-card-attachments" data-testid="draft-attachments">
          {attachmentsField.items.map((att) => (
            <span key={att.text} className="draft-card-attachment">
              <Paperclip aria-hidden />
              <span>{att.text}</span>
            </span>
          ))}
        </div>
      ) : null}

      {/* Outbound checks (mistyped domain, tone, secret) */}
      {visibleChecks.length ? (
        <div className="draft-card-warnings">
          {visibleChecks.map((check) => (
            <p key={`${check.code}:${check.detail}`} className="draft-card-warning" data-testid={`action-card-check-${check.code}`}>
              <CircleAlert aria-hidden />
              <span>{fill(t(`trust.card.check.${check.code}`), { detail: check.detail })}</span>
            </p>
          ))}
        </div>
      ) : null}

      {/* Failure banner (never drops user's edits) */}
      {error ? (
        <p role="alert" className="mt-2.5 flex items-start gap-1.5 text-[13px] leading-5 text-destructive" data-testid="draft-error">
          <CircleAlert aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>{error}</span>
        </p>
      ) : null}

      {/* Footer: left meta (char count / reset), right Discard + Send [v] */}
      <div className="draft-card-footer">
        <div className="draft-card-footer-meta">
          {typeof maxChars === "number" ? (
            <span className={cn("tabular-nums", overLimit && "font-medium text-destructive")} data-testid="draft-char-count">
              {bodyText.length} / {maxChars}
            </span>
          ) : null}
          {hasEdits ? (
            <button
              type="button"
              className="draft-card-reset"
              disabled={disabled}
              onClick={() => { setError(null); setValues(initial); }}
              title={t("action_card.preview.reset_field")}
              data-testid="draft-reset"
            >
              <Undo2 aria-hidden className="h-3 w-3" />
              <span>{t("action_card.preview.edited")}</span>
            </button>
          ) : null}
        </div>

        {!onSubmit ? (
          <DraftCopyActions kind={preview.cls} values={values} body={bodyText} onError={setError} />
        ) : <div className="draft-card-actions">
          <button
            type="button"
            className="draft-card-discard"
            disabled={disabled}
            onClick={() => void run("discard")}
            aria-keyshortcuts="Escape"
            data-testid="draft-discard"
          >
            {pending === "discard" ? <Loader2 aria-hidden className="h-3.5 w-3.5 animate-spin" /> : t("draft_card.action.discard")}
          </button>

          <div ref={menuRef} className="draft-card-split" data-split={canSaveDraft || undefined}>
            <button
              type="button"
              className="draft-card-send-main"
              disabled={disabled || overLimit}
              onClick={() => void run("send")}
              data-testid="draft-send"
            >
              {pending === "send" || pending === "save_draft" ? (
                <Loader2 aria-hidden className="h-3.5 w-3.5 animate-spin" />
              ) : null}
              <span>{pending === "save_draft" ? t("draft_card.action.saving_draft") : sendLabel}</span>
            </button>

            {canSaveDraft ? (
              <>
                <span className="draft-card-split-divider" aria-hidden />
                <button
                  type="button"
                  className="draft-card-send-chevron"
                  disabled={disabled}
                  aria-label={t("draft_card.action.more_options")}
                  aria-expanded={menuOpen}
                  aria-controls={menuId}
                  onClick={() => setMenuOpen((v) => !v)}
                  data-testid="draft-split-toggle"
                >
                  <ChevronDown aria-hidden />
                </button>
              </>
            ) : null}

            {canSaveDraft && menuOpen ? (
              <div id={menuId} role="menu" className="draft-card-menu" data-testid="draft-split-menu">
                <button
                  type="button"
                  role="menuitem"
                  className="draft-card-menu-item"
                  disabled={disabled}
                  onClick={() => void run("save_draft")}
                  data-testid="draft-save-draft"
                >
                  <FileEdit aria-hidden />
                  <span>
                    <span className="draft-card-menu-title">{t("draft_card.action.save_draft")}</span>
                    <span className="draft-card-menu-desc">{t("draft_card.action.save_draft_desc")}</span>
                  </span>
                </button>
              </div>
            ) : null}
          </div>
        </div>}
      </div>
    </div>
  </div>;
}

function settledOutcome(decision: string, t: T): { label: string; tone: "success" | "muted" | "danger" | "warning" } {
  switch (decision) {
    case "send":
    case "allow":
    case "allow_always":
      return { label: t("draft_card.outcome.sent"), tone: "success" };
    case "save_draft":
      return { label: t("draft_card.outcome.saved_draft"), tone: "success" };
    case "discard":
    case "deny":
      return { label: t("draft_card.outcome.discarded"), tone: "muted" };
    case "superseded":
      return { label: t("draft_card.outcome.superseded"), tone: "muted" };
    case "expired":
    case "cancel":
      return { label: t("action_card.outcome.expired"), tone: "warning" };
    default:
      return { label: t("draft_card.outcome.sent"), tone: "muted" };
  }
}

function SettledDraftCard({ data }: { data: DraftCardData }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const bodyId = useId();
  const outcome = settledOutcome(data.decision ?? "discard", t);
  const subject = fieldByKey(data.preview, "subject")?.value
    || fieldByKey(data.preview, "title")?.value
    || fieldByKey(data.preview, "to")?.value
    || data.summary;

  return <div className="draft-card-wrap" data-testid={data.testIdSettled} data-state={data.decision ?? undefined}>
    <div className="action-card-settled" data-action-card="settled" data-tone={outcome.tone}>
      <div className="flex min-w-0 items-center gap-2">
        <span className="action-card-tile action-card-tile-sm" aria-hidden>{kindIcon(data.preview.cls)}</span>
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          aria-controls={bodyId}
          className="flex min-w-0 flex-1 items-center gap-2 rounded-md text-left text-[13px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <span className="action-card-dot" data-tone={outcome.tone} aria-hidden />
          <span className="shrink-0 text-foreground-secondary">{outcome.label}</span>
          {subject ? <span className="min-w-0 truncate text-muted-foreground">{` · ${subject}`}</span> : null}
          <ChevronDown aria-hidden className={cn("ml-auto h-3.5 w-3.5 shrink-0 text-muted-foreground transition-transform duration-150", open && "rotate-180")} />
        </button>
        {data.url ? (
          <a
            href={data.url}
            target="_blank"
            rel="noopener noreferrer"
            className="draft-card-settled-link shrink-0"
            data-testid="draft-settled-link"
          >
            <span>{t("draft_card.outcome.open")}</span>
            <ExternalLink aria-hidden />
          </a>
        ) : null}
      </div>
      {open ? (
        <div id={bodyId} className="action-card-settled-body">
          <ApprovalPreviewView preview={data.preview} />
          {data.edited ? <EditedSummary edited={data.edited} /> : null}
        </div>
      ) : null}
    </div>
  </div>;
}
