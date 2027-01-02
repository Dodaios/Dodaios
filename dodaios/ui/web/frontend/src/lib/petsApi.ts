/**
 * Client for `/api/pets` — the pets the app draws (`docs/pets.md`).
 *
 * Every write returns once the value is on disk; the backend then publishes
 * `PetChanged`, which `useWebSocket` turns into a
 * refetch of the pets query, so a second open window follows along.
 */
import type { PetAnimation } from "@/lib/petStates";

export interface Pet {
  id: string;
  name: string;
  description: string;
  builtin: boolean;
  /**
   * `sprite` draws from `sheet_url`; `motion` from `motion` (a poster and
   * video clips); `shader` from `shader` (a procedural WebGL fragment shader).
   * Absent on an older backend, which only had sprites.
   */
  kind?: PetKind;
  /** 0 for a motion or shader pet. */
  frame_size: number;
  /** Keyed by pet state; a custom pet may leave states out (see STATE_FALLBACKS). Empty for a motion or shader pet. */
  animations: Partial<Record<string, PetAnimation>>;
  /** Empty for a motion or shader pet. */
  sheet_url: string;
  /** Optional one-shot acts (idle flourishes & rich working variations) from `acts_sheet_url`. */
  acts?: Partial<Record<string, PetAnimation>>;
  acts_sheet_url?: string;
  motion?: PetMotionPack;
  shader?: PetShaderPack;
}

export type PetKind = "sprite" | "motion" | "shader";

/** A procedural GLSL fragment shader pet pack (`.frag` / `.glsl`). */
export interface PetShaderPack {
  /** Built-in preset id (e.g. `wisp_swarm`, `mandelbulb`, `mirror_fold`). */
  preset?: string;
  /** Inline GLSL fragment shader source (validated before WebGL compilation). */
  source?: string;
  /** Original `.frag` or `.glsl` filename when uploaded. */
  filename?: string;
}

export type ShaderPet = Pet & { kind: "shader"; shader: PetShaderPack };

export function isShaderPet(pet: Pet | null | undefined): pet is ShaderPet {
  return !!pet && pet.kind === "shader" && !!pet.shader;
}

/** How a mark frames footage (`dodaios/ui/pets/motion.py`). */
export type MotionFrame = "circle" | "rounded" | "square";

/** One state's clip, already resolved through the fallback chain by the backend. */
export interface PetMotionClip {
  /** The clip's file name; equal names mean the same clip. */
  clip: string;
  /** The name the person knows the clip by (the uploaded file name); absent on an older backend. */
  label?: string;
  url: string;
  loop: boolean;
  /** Cut-off of a one-shot clip; null for a loop. */
  max_ms: number | null;
  /** The state whose clip this is (differs from the key when it was borrowed). */
  from: string;
  /** Point kept in view, as fractions of width and height. */
  focal: [number, number];
  zoom: number;
}

/** A motion pet's media: a poster, framing, and a clip per state (`jarvis-motion/1`). */
export interface PetMotionPack {
  poster_url: string;
  frame: MotionFrame;
  /** Below this edge length a mark shows the poster instead of a clip. */
  min_motion_px: number;
  focal: [number, number];
  zoom: number;
  states: Partial<Record<string, PetMotionClip>>;
  /** Optional one-shot gesture clips by name (`lib/presence` GESTURES); absent on an older backend. */
  gestures?: Partial<Record<string, PetMotionClip>>;
  /** Optional clips an idle face plays now and then, once each. */
  idle_variants?: PetMotionClip[];
}

export type MotionPet = Pet & { kind: "motion"; motion: PetMotionPack };

export function isMotionPet(pet: Pet | null | undefined): pet is MotionPet {
  return !!pet && pet.kind === "motion" && !!pet.motion;
}

/** One state's choice in "Create from video": which uploaded clip plays, and how. */
export interface MotionChoice {
  clip: number;
  /** Display name of the clip; the stored file keeps the name the app picked. */
  label?: string;
  loop?: boolean;
  max_ms?: number;
  focal?: [number, number];
  zoom?: number;
}

/** A gesture's clip: one-shot, with the same framing fields as a state. */
export interface MotionGestureSpec {
  /** Display name of the clip; the stored file keeps the name the app picked. */
  label?: string;
  max_ms?: number;
  focal?: [number, number];
  zoom?: number;
}

/** An idle variant is only a clip reference (and its display name). */
export interface MotionVariantSpec {
  /** Display name of the clip; the stored file keeps the name the app picked. */
  label?: string;
}

export interface CreateMotionPetInput {
  poster: Blob;
  clips: File[];
  motions: Partial<Record<string, MotionChoice>>;
  gestures?: Partial<Record<string, MotionGestureSpec & { clip: number }>>;
  idle_variants?: Array<{ clip: number } & MotionVariantSpec>;
  name: string;
  description: string;
  frame?: MotionFrame;
  focal?: [number, number];
  zoom?: number;
}

export interface EditMotionPetInput extends Omit<CreateMotionPetInput, "poster" | "motions" | "gestures" | "idle_variants"> {
  petId: string;
  poster?: Blob;
  motions: Partial<Record<string, Omit<MotionChoice, "clip"> & { clip: string | number }>>;
  gestures?: Partial<Record<string, MotionGestureSpec & { clip: string | number }>>;
  idle_variants?: Array<{ clip: string | number } & MotionVariantSpec>;
  minMotionPx: number;
}

export interface PetsState {
  /** The chosen pet's id (an old install may still hold "none"; see `pickActivePet`). */
  active: string;
  pets: Pet[];
  /** How lively the assistant's face is (`lib/presence` Expressiveness); absent on an older backend. */
  expressiveness?: string;
  /** The active pet's face is the app icon (`[ui] pet_app_icon`); absent on an older backend. */
  app_icon?: boolean;
}

export interface CreatePetInput {
  sheet: File;
  name: string;
  description: string;
  frameSize?: number;
  /** The text of an optional `pet.json`; sent as a plain form field. */
  manifest?: string | null;
}

/** A refused request, carrying the backend's `detail` when it sent one. */
export class PetsRequestError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "PetsRequestError";
    this.status = status;
  }
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  const body = (await response.json().catch(() => null)) as T | { detail?: unknown } | null;
  if (!response.ok) {
    const detail =
      body && typeof body === "object" && "detail" in body && typeof body.detail === "string"
        ? body.detail
        : "";
    throw new PetsRequestError(
      detail || `Pets request failed (${response.status}).`,
      response.status,
    );
  }
  return body as T;
}

function putJson<T>(url: string, payload: unknown): Promise<T> {
  return request<T>(url, {
    method: "PUT",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  });
}

/** An empty sheet in the standard layout (48 px cells, rows in PET_STATES order). */
export const PET_TEMPLATE_URL = "/api/pets/template.png";

export function fetchPets(): Promise<PetsState> {
  return request<PetsState>("/api/pets");
}

export function selectPet(petId: string): Promise<unknown> {
  return putJson("/api/pets/active", { pet_id: petId });
}

export function setPetExpressiveness(level: string): Promise<unknown> {
  return putJson("/api/pets/expressiveness", { level });
}

export function setPetAppIcon(enabled: boolean): Promise<unknown> {
  return putJson("/api/pets/app-icon", { enabled });
}

export function createPet(input: CreatePetInput): Promise<Pet> {
  const form = new FormData();
  form.append("sheet", input.sheet);
  form.append("name", input.name);
  form.append("description", input.description);
  if (input.frameSize) form.append("frame_size", String(input.frameSize));
  if (input.manifest) form.append("manifest", input.manifest);
  // No content-type header: the browser writes the multipart boundary itself.
  return request<Pet>("/api/pets", { method: "POST", body: form });
}

/** Create a motion pet (`POST /api/pets/motion`): a poster, clips and the state table. */
export function createMotionPet(input: CreateMotionPetInput): Promise<Pet> {
  const form = new FormData();
  form.append("poster", input.poster, "poster.png");
  for (const clip of input.clips) form.append("clips", clip);
  const table: Record<string, unknown> = { motions: input.motions };
  if (input.gestures) table.gestures = input.gestures;
  if (input.idle_variants) table.idle_variants = input.idle_variants;
  if (input.frame) table.frame = input.frame;
  if (input.focal) table.focal = input.focal;
  if (input.zoom !== undefined) table.zoom = input.zoom;
  form.append("motions", JSON.stringify(table));
  form.append("name", input.name);
  form.append("description", input.description);
  return request<Pet>("/api/pets/motion", { method: "POST", body: form });
}

/** Existing clip filenames are retained; numeric references index new uploads. */
export function updateMotionPet(input: EditMotionPetInput): Promise<Pet> {
  const form = new FormData();
  if (input.poster) form.append("poster", input.poster, "poster.png");
  for (const clip of input.clips) form.append("clips", clip);
  form.append("motions", JSON.stringify({
    motions: input.motions,
    gestures: input.gestures ?? {},
    idle_variants: input.idle_variants ?? [],
    frame: input.frame,
    focal: input.focal,
    zoom: input.zoom,
    min_motion_px: input.minMotionPx,
  }));
  form.append("name", input.name);
  form.append("description", input.description);
  return request<Pet>(`/api/pets/${encodeURIComponent(input.petId)}/motion`, {
    method: "PUT", body: form,
  });
}

export function deletePet(petId: string): Promise<unknown> {
  return request(`/api/pets/${encodeURIComponent(petId)}`, { method: "DELETE" });
}
