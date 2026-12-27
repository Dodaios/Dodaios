/**
 * Pure rendering helpers for the phone timeline: one row of the folded lead
 * conversation becomes one HTML string. Kept framework-free so the bundle
 * stays tiny and the output is testable as text.
 */
import type { TimelineRow } from "./api";

export function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/** Paragraphs and line breaks only; the phone never renders markup from the model. */
export function formatText(text: string): string {
  return escapeHtml(text.trim())
    .split(/\n{2,}/)
    .map((paragraph) => `<p>${paragraph.replace(/\n/g, "<br>")}</p>`)
    .join("");
}

function normalizeMobileLocale(locale: string): string {
  const primary = String(locale || "en").trim().toLowerCase().replace(/_/g, "-").split("-", 1)[0];
  if (primary === "de") return "de-DE";
  if (primary === "es") return "es-ES";
  if (primary === "zh") return "zh-CN";
  if (primary === "pt") return "pt-PT";
  return "en-US";
}

export function formatTime(tsMs: number, now = Date.now(), locale = "en"): string {
  if (!tsMs) return "";
  const date = new Date(tsMs);
  const tag = normalizeMobileLocale(locale);
  const sameDay = new Date(now).toDateString() === date.toDateString();
  if (sameDay) return date.toLocaleTimeString(tag, { hour: "2-digit", minute: "2-digit" });
  return date.toLocaleDateString(tag, { month: "short", day: "numeric" });
}

type Translate = (key: string, fills?: Record<string, string | number>) => string;

/** The timed "always" offers: 30 minutes, one hour, or this chat only. */
const ALWAYS_TTL: readonly { ttl: number; key: string }[] = [
  { ttl: 1800, key: "always_30m" },
  { ttl: 3600, key: "always_1h" },
  { ttl: 0, key: "always_chat" },
];

export function renderRow(row: TimelineRow, t: Translate, now = Date.now(), locale = "en"): string {
  const time = `<time class="row-time">${escapeHtml(formatTime(row.ts_ms, now, locale))}</time>`;
  switch (row.kind) {
    case "user":
      return `<li class="row row-user" data-id="${escapeHtml(row.id)}"><div class="bubble">${formatText(row.text)}</div>${time}</li>`;
    case "assistant": {
      const listen = row.text
        ? `<button type="button" class="speak-btn" data-speak="${escapeHtml(row.id)}">${escapeHtml(t("listen"))}</button>`
        : "";
      return `<li class="row row-assistant" data-id="${escapeHtml(row.id)}"><div class="bubble">${formatText(row.text)}</div>${listen}${time}</li>`;
    }
    case "approval": {
      const open = row.decision == null;
      const name = row.name ? `<span class="card-name">${escapeHtml(row.name)}</span>` : "";
      const body = row.text ? `<p class="card-text">${escapeHtml(row.text)}</p>` : "";
      const approvalId = escapeHtml(row.approval_id ?? "");
      const actions = open
        ? `<div class="card-actions"><button type="button" class="btn btn-primary" data-approve="${approvalId}" data-decision="allow">${escapeHtml(t("approve"))}</button><button type="button" class="btn btn-quiet" data-approve="${approvalId}" data-decision="deny">${escapeHtml(t("deny"))}</button></div>` +
          `<div class="card-actions card-actions-always">${ALWAYS_TTL.map(
            ({ ttl, key }) =>
              `<button type="button" class="btn btn-quiet" data-approve="${approvalId}" data-decision="allow_always" data-ttl="${ttl}">${escapeHtml(t(key))}</button>`,
          ).join("")}</div>`
        : `<p class="card-decided">${escapeHtml(t(row.decision === "deny" ? "decided_deny" : "decided_allow"))}</p>`;
      return `<li class="row row-card ${open ? "is-open" : "is-settled"}" data-id="${escapeHtml(row.id)}"><div class="card"><p class="card-title">${escapeHtml(t("waiting_you"))}${name}</p>${body}${actions}</div></li>`;
    }
    case "question": {
      const hint = row.answered ? "" : `<p class="card-hint">${escapeHtml(t("question_hint"))}</p>`;
      return `<li class="row row-card ${row.answered ? "is-settled" : "is-open"}" data-id="${escapeHtml(row.id)}"><div class="card"><p class="card-title">${escapeHtml(t("question"))}</p><p class="card-text">${escapeHtml(row.text)}</p>${hint}</div></li>`;
    }
    case "error":
      return `<li class="row row-notice is-error" data-id="${escapeHtml(row.id)}"><p>${escapeHtml(row.text)}</p></li>`;
    case "notice":
    default: {
      if (row.notice_kind === "proactive_insight") {
        const insightId = row.insight_id ?? "";
        const category = row.category ?? "";
        const open = !row.resolved;
        const sources =
          Array.isArray(row.sources) && row.sources.length > 0
            ? `<p class="card-title">${escapeHtml(row.sources.join(" · "))}</p>`
            : "";
        const body = `<div class="card-text">${formatText(row.text)}</div>`;
        let footer: string;
        if (open) {
          const opts = (row.options ?? [])
            .map(
              (opt) =>
                `<button type="button" class="btn ${opt.primary ? "btn-primary" : ""}" data-insight-id="${escapeHtml(insightId)}" data-insight-option="${escapeHtml(opt.id)}" data-insight-prompt="${escapeHtml(opt.prompt ?? "")}" data-insight-label="${escapeHtml(opt.label)}" data-insight-category="${escapeHtml(category)}">${escapeHtml(opt.label)}</button>`,
            )
            .join("");
          const optionsRow = opts ? `<div class="card-actions" style="flex-wrap:wrap">${opts}</div>` : "";
          const feedbackRow = `<div class="card-actions" style="flex-wrap:wrap"><button type="button" class="btn btn-quiet" data-insight-id="${escapeHtml(insightId)}" data-insight-feedback="dismissed" data-insight-category="${escapeHtml(category)}">${escapeHtml(t("proactive_dismiss"))}</button><button type="button" class="btn btn-quiet" data-insight-id="${escapeHtml(insightId)}" data-insight-feedback="less_like_this" data-insight-category="${escapeHtml(category)}">${escapeHtml(t("proactive_less_like_this"))}</button></div>`;
          footer = `${optionsRow}${feedbackRow}`;
        } else {
          let label: string;
          if (row.resolved === "acted") {
            label = row.chosen_option_label
              ? t("proactive_settled_acted_option", { option: row.chosen_option_label })
              : t("proactive_settled_acted");
          } else if (row.resolved === "snoozed") {
            label = t("proactive_settled_snoozed");
          } else if (row.resolved === "not_useful") {
            label = t("proactive_settled_not_useful");
          } else if (row.resolved === "less_like_this") {
            label = t("proactive_settled_less_like_this");
          } else {
            label = t("proactive_settled_dismissed");
          }
          footer = `<p class="card-decided">${escapeHtml(label)}</p>`;
        }
        return `<li class="row row-card ${open ? "is-open" : "is-settled"}" data-id="${escapeHtml(row.id)}" data-insight-id="${escapeHtml(insightId)}"><div class="card">${sources}${body}${footer}</div>${time}</li>`;
      }
      return `<li class="row row-notice" data-id="${escapeHtml(row.id)}"><p>${formatText(row.text)}</p>${time}</li>`;
    }
  }
}

export function renderRows(rows: TimelineRow[], t: Translate, now = Date.now(), locale = "en"): string {
  if (!rows.length) return `<li class="row row-empty"><p>${escapeHtml(t("empty"))}</p></li>`;
  return rows.map((row) => renderRow(row, t, now, locale)).join("");
}
