import type {
  Decision,
  DecisionPage,
  FieldError,
  Glance,
  MobileApi,
  MobileBrainState,
  Receipt,
  Timeline,
  TransferItem,
} from "./api";
import type { Recorder } from "./audio";

export interface AppOptions {
  root: HTMLElement;
  api: MobileApi;
  /** `#pair=CODE` from the opening URL (consumed once). */
  pairingCode?: string;
  /** The service worker registration, when the context is secure. */
  registration?: ServiceWorkerRegistration | null;
  now?: () => number;
}

interface Draft {
  /** option indices picked per question index */
  picks: Map<number, Set<number>>;
  /** typed text per question index */
  texts: Map<number, string>;
}

export interface State {
  screen: "pairing" | "inbox" | "question" | "approval" | "receipt" | "chat" | "glance" | "transfers" | "brain";
  assistant: string;
  pushKey: string;
  pushOn: boolean;
  devicePolicy: string;
  canChat: boolean;
  canTransfer: boolean;
  canSwitchBrain: boolean;
  page: DecisionPage | null;
  detail: Decision | null;
  draft: Draft;
  receipt: Receipt | null;
  operationId: string;
  fieldErrors: FieldError[];
  busy: string;
  note: string;
  lastRefresh: number;
  timeline: Timeline | null;
  recording: Recorder | null;
  lastSeq: number;
  glance: Glance | null;
  transfers: TransferItem[];
  brainState: MobileBrainState | null;
}

export function el<K extends keyof HTMLElementTagNameMap>(
  root: ParentNode,
  selector: string,
): HTMLElementTagNameMap[K] | null {
  return root.querySelector(selector) as HTMLElementTagNameMap[K] | null;
}

export function urlBase64ToUint8Array(base64: string): Uint8Array {
  const padded = base64 + "=".repeat((4 - (base64.length % 4)) % 4);
  const raw = atob(padded.replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

export function newOperationId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
  // RFC-4122-shaped fallback: the server requires the uuid form.
  const hex = () => Math.floor(Math.random() * 16).toString(16);
  let out = "";
  for (let i = 0; i < 32; i++) out += hex();
  return `${out.slice(0, 8)}-${out.slice(8, 12)}-4${out.slice(13, 16)}-8${out.slice(17, 20)}-${out.slice(20)}`;
}
