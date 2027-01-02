/**
 * Renderers for the opt-in Phone Companion Files (resumable transfers) and
 * Brain (remote provider/model switch) screens.
 */
import { ApiError, Unpaired, type MobileApi, type MobileBrainState, type TransferItem } from "./api";
import type { State } from "./app_state";
import { t } from "./strings";

export interface ControlsHost {
  state: State;
  api: MobileApi;
  root: HTMLElement;
  header: (title: string) => string;
  stopPolling: () => void;
  onUnpaired: () => void;
}

export function renderExtScreen(host: ControlsHost): void {
  const body =
    host.state.screen === "transfers"
      ? renderTransfersBody(host.state.transfers, Boolean(host.state.busy))
      : renderBrainBody(host.state.brainState, Boolean(host.state.busy));
  const title = host.state.screen === "transfers" ? t("files_title") : t("brain_title");
  const note = host.state.note ? `<p class="note is-error" role="alert" data-note>${esc(host.state.note)}</p>` : "";
  host.root.innerHTML = `${host.header(title)}${body}${note}`;
}

function handleError(host: ControlsHost, err: unknown): void {
  if (err instanceof Unpaired) {
    host.state.note = t("unpaired");
    host.onUnpaired();
    return;
  }
  host.state.note = err instanceof ApiError ? err.message : t("send_failed");
  renderExtScreen(host);
}

export async function openTransfersScreen(host: ControlsHost): Promise<void> {
  host.stopPolling();
  host.state.screen = "transfers";
  renderExtScreen(host);
  try {
    host.state.transfers = (await host.api.listTransfers()).transfers;
    host.state.note = "";
    renderExtScreen(host);
  } catch (err) {
    handleError(host, err);
  }
}

export async function uploadTransferFromForm(host: ControlsHost, form: HTMLFormElement): Promise<void> {
  const file = (form.elements.namedItem("file") as HTMLInputElement | null)?.files?.[0];
  if (!file || host.state.busy) return;
  host.state.busy = "uploading";
  renderExtScreen(host);
  try {
    await host.api.uploadFileResumable(file);
    host.state.transfers = (await host.api.listTransfers()).transfers;
    host.state.note = "";
  } catch (err) {
    host.state.busy = "";
    handleError(host, err);
    return;
  }
  host.state.busy = "";
  renderExtScreen(host);
}

export async function deleteTransferItem(host: ControlsHost, id: string): Promise<void> {
  try {
    await host.api.deleteTransfer(id);
    host.state.transfers = host.state.transfers.filter((x) => x.id !== id);
    renderExtScreen(host);
  } catch (err) {
    handleError(host, err);
  }
}

export async function openBrainScreen(host: ControlsHost): Promise<void> {
  host.stopPolling();
  host.state.screen = "brain";
  renderExtScreen(host);
  try {
    host.state.brainState = await host.api.getBrain();
    host.state.note = "";
    renderExtScreen(host);
  } catch (err) {
    handleError(host, err);
  }
}

export async function switchBrainFromForm(host: ControlsHost, form: HTMLFormElement): Promise<void> {
  const provider = ((form.elements.namedItem("provider") as HTMLSelectElement | null)?.value ?? "").trim();
  const model = ((form.elements.namedItem("model") as HTMLInputElement | null)?.value ?? "").trim() || undefined;
  if (!provider || host.state.busy) return;
  host.state.busy = "switching";
  renderExtScreen(host);
  try {
    await host.api.switchBrain(provider, model, false);
    host.state.brainState = await host.api.getBrain();
    host.state.note = t("brain_saved");
  } catch (err) {
    host.state.busy = "";
    handleError(host, err);
    return;
  }
  host.state.busy = "";
  renderExtScreen(host);
}

function esc(text: string): string {
  return String(text || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatBytes(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${bytes} B`;
}

export function renderTransfersBody(items: readonly TransferItem[], busy: boolean): string {
  const rows = items.length
    ? items
        .map((item) => {
          const pct = item.total_bytes > 0 ? Math.round((item.received_bytes / item.total_bytes) * 100) : 0;
          const badge =
            item.state === "complete"
              ? t("files_state_complete")
              : item.state === "failed"
                ? t("files_state_failed")
                : `${pct}%`;
          const download =
            item.state === "complete"
              ? `<a class="btn" href="/api/mobile/app/transfers/${encodeURIComponent(item.id)}/download" download="${esc(item.filename)}">${esc(t("files_download"))}</a>`
              : "";
          return `
            <li class="row row-card" data-transfer-id="${esc(item.id)}">
              <div class="card">
                <p class="card-title">${esc(item.filename)}</p>
                <p class="status">${formatBytes(item.received_bytes)} / ${formatBytes(item.total_bytes)} · ${esc(badge)}</p>
                <div class="options">${download}<button type="button" class="btn" data-action="delete-transfer" data-id="${esc(item.id)}" ${busy ? "disabled" : ""}>${esc(t("files_delete"))}</button></div>
              </div>
            </li>`;
        })
        .join("")
    : `<li class="row row-empty"><p>${esc(t("files_empty"))}</p></li>`;
  return `
    <main class="timeline-wrap"><ul class="timeline" data-transfers>${rows}</ul></main>
    <footer class="composer">
      <form data-form="upload-file" class="pair-form">
        <input type="file" name="file" data-file-input ${busy ? "disabled" : ""}>
        <button type="submit" class="btn btn-primary" ${busy ? "disabled" : ""}>${esc(t("files_upload"))}</button>
      </form>
    </footer>`;
}

export function renderBrainBody(state: MobileBrainState | null, busy: boolean): string {
  if (!state) {
    return `<main class="timeline-wrap"><p class="status">${esc(t("loading"))}</p></main>`;
  }
  const activeLine = state.active_provider
    ? `${state.active_provider}${state.active_model ? ` · ${state.active_model}` : ""}`
    : t("brain_none");
  const options = state.providers
    .map((p) => {
      const tag = p.configured ? "" : ` (${t("brain_unconfigured")})`;
      const selected = p.id === state.active_provider ? "selected" : "";
      return `<option value="${esc(p.id)}" ${selected} ${!p.configured ? "disabled" : ""}>${esc(p.label)}${esc(tag)}</option>`;
    })
    .join("");
  return `
    <main class="timeline-wrap">
      <div class="decision-body">
        <section class="card">
          <p class="card-title">${esc(t("brain_active"))}</p>
          <p data-brain-active>${esc(activeLine)}</p>
        </section>
        <form data-form="switch-brain" class="card">
          <label class="card-title" for="brain-provider">${esc(t("brain_provider"))}</label>
          <select id="brain-provider" name="provider" class="option-text" ${busy || !state.available ? "disabled" : ""}>${options}</select>
          <label class="card-title" for="brain-model">${esc(t("brain_model"))}</label>
          <input id="brain-model" name="model" type="text" class="option-text" maxlength="120" value="${esc(state.active_model)}" placeholder="${esc(t("brain_model_placeholder"))}" ${busy || !state.available ? "disabled" : ""}>
          <button type="submit" class="btn btn-primary" ${busy || !state.available ? "disabled" : ""}>${esc(t("brain_apply"))}</button>
        </form>
      </div>
    </main>`;
}
