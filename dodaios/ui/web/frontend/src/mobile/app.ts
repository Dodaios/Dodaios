/**
 * The phone companion V1: a restricted decision surface.
 *
 * Screens (SCR-02..05 of the SDD): pairing, the decision inbox, a question
 * review, an exact-action approval review, and delivery/device state. There
 * is no composer and no microphone — the backend refuses those routes for
 * every phone credential anyway. Drafts live only in memory; nothing about
 * a decision is written to browser storage, and submissions are never
 * queued or replayed offline.
 */
import {
  ApiError,
  type Decision,
  type DecisionPage,
  type DecisionQuestion,
  Unpaired,
} from "./api";
import { blobToPcm16k, canRecord, startRecording } from "./audio";
import { el, newOperationId, urlBase64ToUint8Array, type AppOptions, type State } from "./app_state";
import { deleteTransferItem, openBrainScreen, openTransfersScreen, switchBrainFromForm, uploadTransferFromForm, type ControlsHost } from "./controls";
import { renderRows } from "./rows";
import { language, t } from "./strings";

const POLL_ACTIVE_MS = 3000;
const POLL_IDLE_MS = 10000;

export class PhoneApp {
  private readonly state: State = {
    screen: "pairing",
    glance: null,
    assistant: "",
    pushKey: "",
    pushOn: false,
    devicePolicy: "",
    canChat: false,
    canTransfer: false,
    canSwitchBrain: false,
    page: null,
    detail: null,
    draft: { picks: new Map(), texts: new Map() },
    receipt: null,
    operationId: "",
    fieldErrors: [],
    busy: "",
    note: "",
    lastRefresh: 0,
    timeline: null,
    recording: null,
    lastSeq: -1,
    transfers: [],
    brainState: null,
  };
  private timer: number | null = null;
  private readonly now: () => number;
  /** Row id → text of the last painted timeline, for the listen button. */
  private readonly chatTexts = new Map<string, string>();
  private audio: HTMLAudioElement | null = null;
  private audioUrl: string | null = null;

  constructor(private readonly options: AppOptions) {
    this.now = options.now ?? (() => Date.now());
  }

  async start(): Promise<void> {
    this.options.root.addEventListener("click", (event) => this.onClick(event));
    this.options.root.addEventListener("submit", (event) => this.onSubmit(event));
    this.options.root.addEventListener("change", (event) => this.onChange(event));
    this.options.root.addEventListener("input", (event) => this.onInput(event));
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") void this.refresh(true);
      else this.stopPolling();
    });
    navigator.serviceWorker?.addEventListener?.("message", (event: MessageEvent) => {
      if ((event.data as { type?: string } | null)?.type === "refresh") void this.refresh(true);
    });
    if (this.options.pairingCode) {
      await this.pair(this.options.pairingCode);
      return;
    }
    await this.enterApp(true);
  }

  // ---------------------------------------------------------------- pairing

  private async pair(code: string): Promise<void> {
    this.state.busy = "pairing";
    this.renderPairing();
    try {
      const result = await this.options.api.pair(code, this.deviceName());
      this.state.assistant = result.assistant_name;
      this.state.note = "";
      await this.enterApp();
    } catch (cause) {
      this.state.note =
        cause instanceof ApiError && cause.message ? cause.message : t("pair_failed");
      this.state.busy = "";
      this.renderPairing();
    }
  }

  private deviceName(): string {
    const ua = navigator.userAgent || "";
    if (/iPhone/i.test(ua)) return "iPhone";
    if (/iPad/i.test(ua)) return "iPad";
    if (/Android/i.test(ua)) return "Android phone";
    return t("device_default_name");
  }

  private renderPairing(): void {
    this.state.screen = "pairing";
    this.stopPolling();
    const secure = typeof window !== "undefined" ? window.isSecureContext : true;
    this.options.root.innerHTML = `
      <section class="screen screen-pair">
        <img class="pair-mark" src="/m/icon-192.png" alt="" width="72" height="72">
        <h1>${t("pairing_title")}</h1>
        <p class="lede">${t("pairing_body")}</p>
        <form class="pair-form" data-form="pair">
          <label class="sr-only" for="pair-code">${t("enter_code")}</label>
          <input id="pair-code" name="code" inputmode="text" autocomplete="one-time-code" autocapitalize="characters" spellcheck="false" maxlength="14" placeholder="${t("enter_code")}" ${this.state.busy ? "disabled" : ""}>
          <button type="submit" class="btn btn-primary" ${this.state.busy ? "disabled" : ""}>${this.state.busy ? t("pairing_wait") : t("pair_action")}</button>
        </form>
        ${this.state.note ? `<p class="note is-error" role="alert">${this.escape(this.state.note)}</p>` : ""}
        ${secure ? "" : `<p class="note">${t("needs_https")}</p>`}
      </section>`;
  }

  // ------------------------------------------------------------- shell/app

  private async enterApp(silentUnpaired = false): Promise<void> {
    try {
      const me = await this.options.api.me();
      this.state.assistant = me.assistant_name;
      this.state.pushKey = me.push_key;
      this.state.pushOn = me.push_subscribed;
      this.state.devicePolicy = me.device.policy || "";
      const caps = me.device.capabilities ?? [];
      this.state.canChat = caps.includes("lead.chat");
      this.state.canTransfer = caps.includes("files.transfer");
      this.state.canSwitchBrain = caps.includes("brain.switch");
      document.title = me.assistant_name || document.title;
    } catch (cause) {
      if (cause instanceof Unpaired) {
        this.state.note = silentUnpaired ? "" : t("unpaired");
        this.renderPairing();
        return;
      }
      this.state.note = t("load_failed");
    }
    this.state.screen = "inbox";
    this.renderInbox();
    await this.refresh(true);
  }

  private header(title: string): string {
    return `
      <header class="bar">
        <button type="button" class="icon-btn" data-action="back" aria-label="${t("back")}">‹</button>
        <h1 class="bar-title">${this.escape(title)}</h1>
        <button type="button" class="icon-btn" data-action="menu" aria-label="${t("menu")}">···</button>
      </header>
      <div class="menu" data-menu hidden>
        ${this.state.canChat && this.state.screen !== "chat" ? `<button type="button" class="menu-item" data-action="open-chat">${t("chat")}</button>` : ""}
        ${this.state.canChat && this.state.screen !== "glance" ? `<button type="button" class="menu-item" data-action="open-glance">${t("glance")}</button>` : ""}
        ${this.state.canTransfer && this.state.screen !== "transfers" ? `<button type="button" class="menu-item" data-action="open-transfers">${t("files")}</button>` : ""}
        ${this.state.canSwitchBrain && this.state.screen !== "brain" ? `<button type="button" class="menu-item" data-action="open-brain">${t("brain")}</button>` : ""}
        <button type="button" class="menu-item" data-action="toggle-push">${this.state.pushOn ? t("notifications_off") : t("notifications_on")}</button>
        <button type="button" class="menu-item is-danger" data-action="unpair">${t("unpair")}</button>
      </div>`;
  }

  // --------------------------------------------------------------- inbox

  private renderInbox(): void {
    this.state.screen = "inbox";
    const page = this.state.page;
    const items = page?.items ?? [];
    const cards = items.length
      ? items.map((d) => this.decisionCard(d)).join("")
      : `<li class="row row-empty"><p>${this.state.page ? t("inbox_empty") : t("loading")}</p></li>`;
    this.options.root.innerHTML = `
      ${this.header(this.state.assistant || t("title"))}
      <p class="status" data-status>${this.escape(this.statusLine())}</p>
      <main class="timeline-wrap"><ul class="timeline" data-inbox>${cards}</ul></main>
      ${this.state.note ? `<p class="note is-error" role="alert" data-note>${this.escape(this.state.note)}</p>` : ""}
      <footer class="inbox-foot">
        <button type="button" class="btn" data-action="refresh">${t("refresh")}</button>
        ${page?.next_cursor ? `<button type="button" class="btn" data-action="more">${t("more")}</button>` : ""}
      </footer>`;
  }

  private decisionCard(d: Decision): string {
    const kindKey = d.kind === "question" ? "kind_question" : "kind_approval";
    const stateKey =
      d.state === "pending" ? "state_pending" : d.state === "desktop_required" ? "state_desktop" : "state_other";
    const open = d.state === "pending" || d.state === "desktop_required";
    return `
      <li class="row row-card">
        <button type="button" class="card decision-card ${d.state === "pending" ? "" : "is-locked"}" data-action="open" data-id="${this.escape(d.id)}" ${open ? "" : "disabled"}>
          <span class="decision-kind">${t(kindKey)}</span>
          <span class="decision-title">${this.escape(d.session_title || d.session_id)}</span>
          <span class="decision-state">${t(stateKey)}</span>
        </button>
      </li>`;
  }

  private statusLine(): string {
    const page = this.state.page;
    if (!page) return this.state.busy ? t("loading") : "";
    const pending = page.items.filter((d) => d.state === "pending").length;
    const bits: string[] = [];
    if (pending) bits.push(t("pending_count", { count: pending }));
    if (this.state.lastRefresh) bits.push(t("refreshed_at", { time: this.clock(this.state.lastRefresh) }));
    return bits.join(" · ");
  }

  private clock(ms: number): string {
    try {
      return new Date(ms).toLocaleTimeString(language() === "zh" ? "zh-CN" : language(), {
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch {
      return "";
    }
  }

  // ------------------------------------------------------------- detail

  private async openDecision(id: string): Promise<void> {
    this.state.busy = "detail";
    this.setNote("");
    let detail: Decision;
    try {
      detail = await this.options.api.decision(id);
    } catch (cause) {
      this.state.busy = "";
      if (cause instanceof Unpaired) {
        this.state.note = t("unpaired");
        this.renderPairing();
        return;
      }
      this.state.note = cause instanceof ApiError ? cause.message : t("load_failed");
      this.renderInbox();
      return;
    }
    this.state.busy = "";
    this.state.detail = detail;
    this.state.draft = { picks: new Map(), texts: new Map() };
    this.state.fieldErrors = [];
    // Pre-fill nothing: recommendations are never silently submitted, and
    // accepted fields stay read-only from authoritative state.
    if (detail.kind === "question") this.renderQuestion();
    else this.renderApproval();
  }

  private backToInbox(): void {
    this.state.detail = null;
    this.state.receipt = null;
    this.state.screen = "inbox";
    this.renderInbox();
    void this.refresh(true);
  }

  // ---------------------------------------------------------- question UI

  private renderQuestion(): void {
    const d = this.state.detail;
    if (!d || d.kind !== "question") return;
    this.state.screen = "question";
    const questions = d.questions ?? [];
    const canAnswer = d.state === "pending" && d.capabilities.answer;
    const body = questions
      .map((q) => this.questionBlock(q, canAnswer))
      .join("");
    const desktopNote =
      d.state === "desktop_required"
        ? `<p class="note">${t("desktop_required")}</p>`
        : "";
    this.options.root.innerHTML = `
      ${this.header(d.session_title || t("kind_question"))}
      <p class="status" data-status>${this.escape(this.statusLine())}</p>
      <main class="timeline-wrap"><div class="decision-body">${body}${desktopNote}</div></main>
      ${this.state.note ? `<p class="note is-error" role="alert" data-note>${this.escape(this.state.note)}</p>` : ""}
      <footer class="composer">
        <button type="submit" form="decision-form" class="btn btn-primary" ${canAnswer && !this.state.busy ? "" : "disabled"}>${t("submit_answers")}</button>
      </footer>
      <form id="decision-form" data-form="answers" hidden></form>`;
  }

  private questionBlock(q: DecisionQuestion, interactive: boolean): string {
    const accepted = q.accepted_answer;
    const isAnswered = q.answered || accepted !== null || !interactive;
    const fieldErrors = this.state.fieldErrors
      .filter((e) => e.index === q.index)
      .map((e) => `<p class="field-error" data-qerror="${q.index}">${this.escape(e.message)}</p>`)
      .join("");
    const options = q.options
      .map((opt) => {
        const checked =
          accepted?.option_index === opt.index ||
          (accepted?.option_indices ?? []).includes(opt.index) ||
          this.state.draft.picks.get(q.index)?.has(opt.index);
        const recommended = opt.index === 0 && q.options.length > 0;
        return `
          <label class="option ${isAnswered ? "is-locked" : ""}">
            <input type="${q.multi ? "checkbox" : "radio"}" name="q${q.index}" value="${opt.index}" ${checked ? "checked" : ""} ${isAnswered ? "disabled" : ""}>
            <span>${this.escape(opt.label)}${recommended ? ` <em class="rec">${t("recommended")}</em>` : ""}</span>
          </label>`;
      })
      .join("");
    const text =
      q.allow_text && !isAnswered
        ? `<input type="text" class="option-text" data-qtext="${q.index}" maxlength="20000" placeholder="${t("own_answer")}" value="${this.escape(this.state.draft.texts.get(q.index) ?? "")}">`
        : "";
    return `
      <section class="card question-card" data-q="${q.index}">
        <p class="card-title">${this.escape(q.prompt)}${q.required ? ` <span class="req">*</span>` : ""}</p>
        ${isAnswered && accepted?.answer ? `<p class="accepted">${t("accepted_answer")}: ${this.escape(accepted.answer)}</p>` : ""}
        <div class="options" role="${q.multi ? "group" : "radiogroup"}">${options}</div>
        ${text}
        ${fieldErrors}
      </section>`;
  }

  // -------------------------------------------------------- approval UI

  private renderApproval(): void {
    const d = this.state.detail;
    if (!d || d.kind !== "approval") return;
    this.state.screen = "approval";
    const a = d.action;
    const canDecide = d.state === "pending" && (d.capabilities.allow_once || d.capabilities.deny_once);
    const fields = a
      ? `
        ${a.target ? `<p class="field"><span class="field-label">${t("action_target")}</span> ${this.escape(a.target)}</p>` : ""}
        ${a.consequences ? `<p class="field"><span class="field-label">${t("action_consequences")}</span> ${this.escape(a.consequences)}</p>` : ""}
        ${a.safe_parameters ? `<pre class="safe-params">${this.escape(a.safe_parameters)}</pre>` : ""}`
      : "";
    const desktopNote =
      d.state === "desktop_required"
        ? `<p class="note">${t("desktop_required")}</p>`
        : "";
    this.options.root.innerHTML = `
      ${this.header(d.session_title || t("kind_approval"))}
      <p class="status" data-status>${this.escape(this.statusLine())}</p>
      <main class="timeline-wrap"><div class="decision-body">
        <section class="card">
          <p class="card-title">${this.escape(a?.name || t("kind_approval"))}</p>
          ${fields}
        </section>
        ${desktopNote}
      </div></main>
      ${this.state.note ? `<p class="note is-error" role="alert" data-note>${this.escape(this.state.note)}</p>` : ""}
      <footer class="composer approval-foot">
        <button type="button" class="btn btn-primary" data-action="approve" data-decision="allow_once" ${canDecide && !this.state.busy ? "" : "disabled"}>${t("allow_once")}</button>
        <button type="button" class="btn" data-action="approve" data-decision="deny_once" ${canDecide && !this.state.busy ? "" : "disabled"}>${t("deny_once")}</button>
      </footer>`;
  }

  // ------------------------------------------------------------- receipt

  private renderReceipt(): void {
    const r = this.state.receipt;
    this.state.screen = "receipt";
    const stateKey =
      r?.dispatch_state === "acknowledged" || r?.dispatch_state === "accepted"
        ? "receipt_accepted"
        : r?.dispatch_state === "uncertain"
          ? "receipt_uncertain"
          : r?.outcome === "expired" || r?.dispatch_state === "expired"
            ? "receipt_expired"
            : "receipt_other";
    this.options.root.innerHTML = `
      ${this.header(t("receipt_title"))}
      <main class="timeline-wrap"><div class="decision-body">
        <section class="card">
          <p class="card-title">${t(stateKey)}</p>
          <p class="muted">${this.escape(r?.decision_id ?? "")}</p>
        </section>
        ${r?.dispatch_state === "uncertain" ? `<button type="button" class="btn" data-action="recheck">${t("recheck")}</button>` : ""}
      </div></main>
      <footer class="composer"><button type="button" class="btn btn-primary" data-action="back-inbox">${t("back_to_inbox")}</button></footer>`;
  }

  // ---------------------------------------------------------------- glance

  private async openGlance(): Promise<void> {
    this.stopPolling();
    this.state.screen = "glance";
    this.renderGlance();
    try {
      this.state.glance = await this.options.api.glance();
      this.state.note = "";
    } catch (cause) {
      if (cause instanceof Unpaired) {
        this.state.note = t("unpaired");
        this.renderPairing();
        return;
      }
      this.state.note = t("load_failed");
    }
    if (this.state.screen === "glance") this.renderGlance();
  }

  private renderGlance(): void {
    const glance = this.state.glance;
    const lang = language();
    const when = (iso: string | null): string => {
      const date = iso ? new Date(iso) : null;
      return date && !Number.isNaN(date.getTime()) ? date.toLocaleString(lang, { dateStyle: "medium", timeStyle: "short" }) : "";
    };
    const money = (value: number, currency: string): string =>
      new Intl.NumberFormat(lang, { style: "currency", currency }).format(value);
    const rows = glance
      ? glance.reminders.length
        ? glance.reminders
            .map(
              (r) => `<li class="row row-card"><div class="card">
                <span class="decision-title">${this.escape(r.text)}</span>
                <span class="decision-state">${r.overdue ? `${t("glance_overdue")} · ` : ""}${this.escape(when(r.due_at))}</span>
              </div></li>`,
            )
            .join("")
        : `<li class="row row-empty"><p>${t("glance_empty")}</p></li>`
      : `<li class="row row-empty"><p>${t("loading")}</p></li>`;
    const spend = glance?.spend;
    const spendCard = spend
      ? `<section class="card"><p class="card-title">${t("glance_spend")}</p>
          <p>${this.escape(t("glance_spend_line", { usd: money(spend.cost_usd, "USD"), eur: money(spend.cost_usd * spend.eur_per_usd, "EUR"), tokens: spend.tokens_total.toLocaleString(lang) }))}</p>
          ${spend.subscription_usd > 0 ? `<p class="muted">${this.escape(t("glance_subscription", { usd: money(spend.subscription_usd, "USD") }))}</p>` : ""}
        </section>`
      : "";
    this.options.root.innerHTML = `
      ${this.header(t("glance"))}
      <main class="timeline-wrap">
        ${spendCard}
        <h2 class="card-title">${t("glance_reminders")}</h2>
        <ul class="timeline" data-glance>${rows}</ul>
      </main>
      ${this.state.note ? `<p class="note is-error" role="alert" data-note>${this.escape(this.state.note)}</p>` : ""}
      <footer class="inbox-foot">
        <button type="button" class="btn" data-action="open-glance">${t("refresh")}</button>
        <button type="button" class="btn" data-action="back-inbox">${t("back_to_inbox")}</button>
      </footer>`;
  }

  // ------------------------------------------------------------------ chat

  private openChat(): void {
    this.state.screen = "chat";
    this.renderChat();
    void this.refreshChat(true);
  }

  private renderChat(): void {
    this.options.root.innerHTML = `
      ${this.header(this.state.assistant || t("title"))}
      <p class="status" data-status>${this.escape(this.chatStatusLine())}</p>
      <main class="timeline-wrap"><ul class="timeline" data-timeline></ul></main>
      ${this.state.note ? `<p class="note is-error" role="alert" data-note>${this.escape(this.state.note)}</p>` : ""}
      <form class="composer" data-form="send">
        <textarea name="text" rows="1" placeholder="${t("placeholder")}" aria-label="${t("placeholder")}"></textarea>
        ${canRecord() ? `<button type="button" class="icon-btn ${this.state.recording ? "is-recording" : ""}" data-action="record" aria-label="${this.state.recording ? t("stop") : t("record")}">${this.state.recording ? "■" : "●"}</button>` : ""}
        <button type="submit" class="btn btn-primary" data-send>${t("send")}</button>
      </form>`;
    this.paintTimeline(true);
  }

  private chatStatusLine(): string {
    const timeline = this.state.timeline;
    if (this.state.busy === "transcribing") return t("transcribing");
    if (this.state.recording) return t("recording");
    if (!timeline) return t("loading");
    if (timeline.pending_approvals.length) return t("approvals_waiting", { count: timeline.pending_approvals.length });
    if (timeline.waiting) return t("needs_you");
    if (timeline.running) return t("running");
    return "";
  }

  private paintTimeline(force = false): void {
    const list = el<"ul">(this.options.root, "[data-timeline]");
    const status = el<"p">(this.options.root, "[data-status]");
    if (status) status.textContent = this.chatStatusLine();
    const timeline = this.state.timeline;
    if (!list || !timeline) return;
    if (!force && timeline.last_seq === this.state.lastSeq) return;
    const wrap = list.parentElement;
    const atBottom = !wrap || wrap.scrollHeight - wrap.scrollTop - wrap.clientHeight < 80;
    this.chatTexts.clear();
    for (const row of timeline.rows) this.chatTexts.set(row.id, row.text);
    list.innerHTML = renderRows(timeline.rows, t, this.now(), language());
    this.state.lastSeq = timeline.last_seq;
    if (atBottom && wrap) wrap.scrollTop = wrap.scrollHeight;
  }

  private async refreshChat(immediate = false): Promise<void> {
    if (this.state.screen !== "chat") return;
    this.stopPolling();
    if (immediate || this.state.timeline === null) {
      try {
        this.state.timeline = await this.options.api.lead();
        if (this.state.note === t("load_failed") || this.state.note === t("offline")) {
          this.state.note = "";
        }
        this.paintTimeline();
      } catch (cause) {
        if (cause instanceof Unpaired) {
          this.state.note = t("unpaired");
          this.renderPairing();
          return;
        }
        this.setNote(t("offline"));
      }
    }
    if (document.visibilityState === "hidden") return;
    const active = Boolean(this.state.timeline?.running || this.state.timeline?.waiting);
    this.timer = window.setTimeout(
      () => void this.refreshChat(true),
      active ? POLL_ACTIVE_MS : POLL_IDLE_MS,
    );
  }

  private async sendTyped(form: HTMLFormElement): Promise<void> {
    const area = form.elements.namedItem("text") as HTMLTextAreaElement | null;
    const text = (area?.value ?? "").trim();
    if (!text || this.state.busy) return;
    this.state.busy = "sending";
    const button = el<"button">(form, "[data-send]");
    if (button) button.disabled = true;
    try {
      await this.options.api.sendMessage(text);
      if (area) area.value = "";
      this.setNote("");
      await this.refreshChat(true);
    } catch (cause) {
      this.setNote(
        cause instanceof Unpaired
          ? t("unpaired")
          : cause instanceof ApiError
            ? cause.message
            : t("send_failed"),
      );
    } finally {
      this.state.busy = "";
      if (button) button.disabled = false;
    }
  }

  private async decideApproval(
    approvalId: string,
    decision: "allow" | "deny" | "allow_always",
    ttlS = 0,
  ): Promise<void> {
    try {
      await this.options.api.decide(approvalId, decision, ttlS);
    } catch (cause) {
      this.setNote(cause instanceof ApiError ? cause.message : t("send_failed"));
    }
    await this.refreshChat(true);
  }

  private async speakRow(rowId: string): Promise<void> {
    const text = this.chatTexts.get(rowId);
    if (!text || this.state.busy === "speaking") return;
    this.state.busy = "speaking";
    this.setNote("");
    try {
      const blob = await this.options.api.speak(text.slice(0, 4000));
      if (this.audioUrl) URL.revokeObjectURL(this.audioUrl);
      this.audioUrl = URL.createObjectURL(blob);
      this.audio ??= new Audio();
      this.audio.src = this.audioUrl;
      await this.audio.play();
    } catch {
      this.setNote(t("speak_failed"));
    } finally {
      this.state.busy = "";
    }
  }

  private async toggleRecording(): Promise<void> {
    if (this.state.recording) {
      const recorder = this.state.recording;
      this.state.recording = null;
      this.state.busy = "transcribing";
      this.renderChat();
      try {
        const blob = await recorder.stop();
        const pcm = await blobToPcm16k(blob);
        await this.options.api.voiceNote(pcm, language());
        this.setNote("");
      } catch (cause) {
        this.setNote(cause instanceof ApiError ? cause.message : t("voice_failed"));
      } finally {
        this.state.busy = "";
        this.renderChat();
        await this.refreshChat(true);
      }
      return;
    }
    try {
      this.state.recording = await startRecording();
      this.renderChat();
    } catch {
      this.setNote(t("microphone_denied"));
    }
  }

  // ------------------------------------------------------------ polling

  async refresh(immediate = false): Promise<void> {
    if (this.state.screen === "chat") {
      await this.refreshChat(immediate);
      return;
    }
    if (this.state.screen === "pairing" || this.state.screen === "receipt" || this.state.screen === "glance" || this.state.screen === "transfers" || this.state.screen === "brain") return;
    this.stopPolling();
    if (immediate || this.state.page === null) {
      try {
        const page = await this.options.api.decisions();
        this.state.page = page;
        this.state.lastRefresh = this.now();
        if (this.state.note === t("load_failed") || this.state.note === t("offline")) {
          this.state.note = "";
        }
        if (this.state.screen === "inbox") this.renderInbox();
        else this.paintStatus();
      } catch (cause) {
        if (cause instanceof Unpaired) {
          this.state.note = t("unpaired");
          this.renderPairing();
          return;
        }
        this.setNote(t("offline"));
      }
    }
    if (document.visibilityState === "hidden") return;
    const pending = this.state.page?.items.some((d) => d.state === "pending");
    this.timer = window.setTimeout(
      () => void this.refresh(true),
      pending ? POLL_ACTIVE_MS : POLL_IDLE_MS,
    );
  }

  private stopPolling(): void {
    if (this.timer !== null) window.clearTimeout(this.timer);
    this.timer = null;
  }

  private paintStatus(): void {
    const status = el<"p">(this.options.root, "[data-status]");
    if (status) status.textContent = this.statusLine();
  }

  private setNote(text: string): void {
    this.state.note = text;
    const note = el<"p">(this.options.root, "[data-note]");
    if (note) {
      note.textContent = text;
      note.hidden = !text;
    } else if (text && this.state.screen !== "pairing") {
      if (this.state.screen === "chat") this.renderChat();
      else this.renderInbox();
    }
  }

  // ------------------------------------------------------------ actions

  private onSubmit(event: Event): void {
    const form = event.target as HTMLFormElement;
    event.preventDefault();
    if (form.dataset.form === "pair") {
      const input = form.elements.namedItem("code") as HTMLInputElement | null;
      const code = (input?.value ?? "").replace(/[^A-Za-z0-9]/g, "").toUpperCase();
      if (code) void this.pair(code);
    } else if (form.dataset.form === "answers") void this.submitAnswers();
    else if (form.dataset.form === "send") void this.sendTyped(form);
    else if (form.dataset.form === "upload-file") void uploadTransferFromForm(this.extHost(), form);
    else if (form.dataset.form === "switch-brain") void switchBrainFromForm(this.extHost(), form);
  }

  private clearFieldError(qIndex: number): void {
    if (!this.state.fieldErrors.length) return;
    this.state.fieldErrors = this.state.fieldErrors.filter((e) => e.index !== qIndex);
    this.options.root
      .querySelectorAll(`[data-qerror="${qIndex}"]`)
      .forEach((node) => node.remove());
  }

  private onChange(event: Event): void {
    const input = event.target as HTMLInputElement;
    const qIndex = Number(input.closest?.("[data-q]")?.getAttribute("data-q"));
    if (!Number.isInteger(qIndex)) return;
    const d = this.state.detail;
    const q = d?.questions?.find((item) => item.index === qIndex);
    if (!d || !q || q.answered || q.accepted_answer) return;
    const set = this.state.draft.picks.get(qIndex) ?? new Set<number>();
    this.clearFieldError(qIndex);
    const value = Number(input.value);
    if (input.type === "checkbox") {
      if (input.checked) set.add(value);
      else set.delete(value);
    } else {
      set.clear();
      set.add(value);
    }
    this.state.draft.picks.set(qIndex, set);
  }

  private onInput(event: Event): void {
    const input = event.target as HTMLInputElement;
    const qIndex = Number(input.dataset.qtext);
    if (!Number.isInteger(qIndex)) return;
    this.clearFieldError(qIndex);
    this.state.draft.texts.set(qIndex, input.value);
  }

  private collectAnswers(): { index: number; option_indices?: number[]; text?: string }[] | null {
    const d = this.state.detail;
    if (!d?.questions) return null;
    const out: { index: number; option_indices?: number[]; text?: string }[] = [];
    for (const q of d.questions) {
      if (q.answered || q.accepted_answer) continue; // accepted fields are read-only
      const picks = [...(this.state.draft.picks.get(q.index) ?? [])].sort((a, b) => a - b);
      const text = (this.state.draft.texts.get(q.index) ?? "").trim();
      if (picks.length && text) return null; // contract: exactly one of the two
      if (picks.length) {
        out.push({ index: q.index, option_indices: picks });
      } else if (text) {
        out.push({ index: q.index, text });
      } else {
        return null; // every unanswered required field must be present
      }
    }
    return out;
  }

  private async submitAnswers(): Promise<void> {
    const d = this.state.detail;
    if (!d || this.state.busy) return;
    const answers = this.collectAnswers();
    if (answers === null) {
      this.setNote(t("incomplete_answers"));
      return;
    }
    this.state.busy = "submitting";
    this.renderQuestion();
    const operationId = newOperationId();
    this.state.operationId = operationId;
    try {
      const receipt = await this.options.api.submitAnswers(d.id, operationId, d.revision, answers);
      this.state.receipt = receipt;
      this.renderReceipt();
    } catch (cause) {
      await this.handleSubmitError(cause, operationId);
    } finally {
      this.state.busy = "";
      this.repaintDetail();
    }
  }

  private async submitApproval(decision: "allow_once" | "deny_once"): Promise<void> {
    const d = this.state.detail;
    if (!d || this.state.busy) return;
    this.state.busy = "submitting";
    this.renderApproval();
    const operationId = newOperationId();
    this.state.operationId = operationId;
    try {
      const receipt = await this.options.api.submitApproval(d.id, operationId, d.revision, decision);
      this.state.receipt = receipt;
      this.renderReceipt();
    } catch (cause) {
      await this.handleSubmitError(cause, operationId);
    } finally {
      this.state.busy = "";
      this.repaintDetail();
    }
  }

  /** Repaint the detail screen after a submit settles so controls re-enable. */
  private repaintDetail(): void {
    if (this.state.screen === "question") this.renderQuestion();
    else if (this.state.screen === "approval") this.renderApproval();
  }

  private async handleSubmitError(cause: unknown, operationId: string): Promise<void> {
    if (cause instanceof Unpaired) {
      this.state.note = t("unpaired");
      this.renderPairing();
      return;
    }
    if (cause instanceof ApiError) {
      if (cause.status === 409) {
        // Stale revision or resolved elsewhere: reload authoritative state.
        this.setNote(t("stale_revision"));
        await this.openDecision(this.state.detail?.id ?? "");
        return;
      }
      if (cause.status === 410) {
        this.setNote(t("decision_expired"));
        this.backToInbox();
        return;
      }
      if (cause.status === 422) {
        this.state.fieldErrors = cause.fieldErrors;
        this.setNote(cause.fieldErrors.length ? "" : t("invalid_answers"));
        return;
      }
    }
    // Unknown delivery (5xx or network failure): reconcile by operation id, never blind retry.
    try {
      const receipt = await this.options.api.operation(operationId);
      this.state.receipt = receipt;
      this.renderReceipt();
      return;
    } catch {
      /* fall through to the generic note */
    }
    this.setNote(cause instanceof ApiError && cause.message ? cause.message : t("send_failed"));
  }

  private async recheckOperation(): Promise<void> {
    const operationId = this.state.operationId;
    if (!operationId) return;
    try {
      this.state.receipt = await this.options.api.operation(operationId);
      this.renderReceipt();
    } catch {
      this.setNote(t("offline"));
    }
  }

  private onClick(event: Event): void {
    const target = (event.target as HTMLElement).closest<HTMLElement>(
      "[data-action],[data-approve],[data-speak],[data-insight-option],[data-insight-feedback]",
    );
    if (!target) {
      // Option picks are handled by onChange; nothing else to do here.
      return;
    }
    if (target.dataset.speak) {
      void this.speakRow(target.dataset.speak);
      return;
    }
    if (target.dataset.approve !== undefined) {
      const raw = target.dataset.decision;
      const decision =
        raw === "deny" ? "deny" : raw === "allow_always" ? "allow_always" : "allow";
      void this.decideApproval(
        target.dataset.approve,
        decision,
        Number(target.dataset.ttl ?? 0) || 0,
      );
      return;
    }
    const decision = target.dataset.decision;
    if (decision === "allow_once" || decision === "deny_once") {
      void this.submitApproval(decision);
      return;
    }
    const id = target.dataset.id;
    if (target.dataset.insightOption !== undefined) {
      void this.actInsightOption(target);
      return;
    }
    if (target.dataset.insightFeedback !== undefined) {
      void this.sendInsightFeedback(target);
      return;
    }
    switch (target.dataset.action) {
      case "open":
        if (id) void this.openDecision(id);
        break;
      case "open-chat":
        this.openChat();
        break;
      case "open-glance":
        void this.openGlance();
        break;
      case "open-transfers": void openTransfersScreen(this.extHost()); break;
      case "delete-transfer": if (id) void deleteTransferItem(this.extHost(), id); break;
      case "open-brain": void openBrainScreen(this.extHost()); break;
      case "record":
        void this.toggleRecording();
        break;
      case "back":
      case "back-inbox":
        this.backToInbox();
        break;
      case "menu": {
        const menu = el<"div">(this.options.root, "[data-menu]");
        if (menu) menu.hidden = !menu.hidden;
        break;
      }
      case "toggle-push":
        void this.togglePush();
        break;
      case "unpair":
        void this.unpair();
        break;
      case "refresh":
        void this.refresh(true);
        break;
      case "more":
        void this.loadMore();
        break;
      case "recheck":
        void this.recheckOperation();
        break;
      case "approve":
        break; // handled via data-decision above
      default:
        break;
    }
  }

  private async loadMore(): Promise<void> {
    const cursor = this.state.page?.next_cursor;
    if (!cursor) return;
    try {
      const page = await this.options.api.decisions(cursor);
      const seen = new Set((this.state.page?.items ?? []).map((d) => d.id));
      const merged: DecisionPage = {
        items: [...(this.state.page?.items ?? []), ...page.items.filter((d) => !seen.has(d.id))],
        next_cursor: page.next_cursor,
        as_of: page.as_of,
      };
      this.state.page = merged;
      this.renderInbox();
    } catch {
      this.setNote(t("offline"));
    }
  }

  private extHost(): ControlsHost {
    return { state: this.state, api: this.options.api, root: this.options.root, header: (title) => this.header(title), stopPolling: () => this.stopPolling(), onUnpaired: () => this.renderPairing() };
  }
  private async actInsightOption(target: HTMLElement): Promise<void> {
    const { insightId = "", insightOption = "", insightPrompt = "", insightLabel = "", insightCategory = "" } = target.dataset;
    if (target instanceof HTMLButtonElement) target.disabled = true;
    try {
      if (insightPrompt.trim()) await this.options.api.sendMessage(insightPrompt.trim());
      if (insightId) await this.options.api.insightFeedback(insightId, { outcome: "acted", option_id: insightOption, option_label: insightLabel, ...(insightCategory ? { category: insightCategory } : {}) });
      this.setNote(""); await this.refresh(true);
    } catch (cause) { if (cause instanceof Unpaired) { this.state.note = t("unpaired"); this.renderPairing(); return; } this.setNote(cause instanceof ApiError ? cause.message : t("send_failed")); await this.refresh(true); }
  }
  private async sendInsightFeedback(target: HTMLElement): Promise<void> {
    const { insightId = "", insightFeedback = "", insightCategory = "" } = target.dataset;
    const outcome = insightFeedback === "less_like_this" || insightFeedback === "not_useful" || insightFeedback === "snoozed" ? insightFeedback : "dismissed";
    if (target instanceof HTMLButtonElement) target.disabled = true;
    try {
      if (insightId) await this.options.api.insightFeedback(insightId, { outcome, ...(insightCategory ? { category: insightCategory } : {}) });
      this.setNote(""); await this.refresh(true);
    } catch (cause) { if (cause instanceof Unpaired) { this.state.note = t("unpaired"); this.renderPairing(); return; } this.setNote(cause instanceof ApiError ? cause.message : t("send_failed")); await this.refresh(true); }
  }

  private async togglePush(): Promise<void> {
    const menu = el<"div">(this.options.root, "[data-menu]");
    if (menu) menu.hidden = true;
    const registration = this.options.registration;
    if (!registration || !("pushManager" in registration) || !this.state.pushKey) {
      this.setNote(t("notifications_unavailable"));
      return;
    }
    try {
      if (this.state.pushOn) {
        const existing = await registration.pushManager.getSubscription();
        await existing?.unsubscribe();
        await this.options.api.unsubscribePush();
        this.state.pushOn = false;
      } else {
        const permission = await Notification.requestPermission();
        if (permission !== "granted") {
          this.setNote(t("notifications_denied"));
          return;
        }
        const subscription = await registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: urlBase64ToUint8Array(this.state.pushKey) as BufferSource,
        });
        await this.options.api.subscribePush(subscription.toJSON());
        this.state.pushOn = true;
      }
      this.setNote("");
      if (this.state.screen === "chat") this.renderChat();
      else this.renderInbox();
    } catch (cause) {
      this.setNote(cause instanceof ApiError ? cause.message : t("notifications_unavailable"));
    }
  }

  private async unpair(): Promise<void> {
    if (!window.confirm(t("unpair_confirm"))) return;
    let revoked = true;
    try {
      // Here too: a computer that cannot be reached keeps sending to a live subscription.
      const pushes = await this.options.registration?.pushManager?.getSubscription();
      await pushes?.unsubscribe();
    } catch {
      /* no push support here: nothing was subscribed */
    }
    try {
      await this.options.api.unpair();
    } catch {
      // Local sign-out still happens, but the phone must not claim the
      // server revoked access it never confirmed (SCR-05).
      revoked = false;
    }
    this.state.note = revoked ? t("unpaired_done") : t("unpair_remote_may_remain");
    this.renderPairing();
  }

  private escape(text: string): string {
    return text
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }
}
