/** The same redacted projection used by the physical workstation in UE. */
export type Language = "de" | "en" | "es" | "pt" | "zh";
export type DeskEdit = {
  name: string;
  lines: string[];
  paths: string[];
  offset: number;
  /** One source location per signed patch line. Zero is unanchored. */
  positions?: number[];
  truncated?: boolean;
  encoding?: "utf8" | "utf8-bom";
  eol?: "lf" | "crlf";
  diff: boolean;
  revision: string;
  operation: string;
  snapshot: boolean;
  start: number;
  end: number;
  step: number;
};
export type DeskAction = { phase: string; result: string; stamp: string };
export type DeskData = {
  lang: Language;
  /** Only the shared vacant workstation in the public atlas. */
  vacant?: boolean;
  seat: number;
  scope: number;
  label: string;
  badge: string;
  runner: string;
  project: string;
  partner: string;
  state: string;
  activity: string;
  running: boolean;
  files: number;
  passed: number;
  failed: number;
  shell: string;
  shellState: string;
  terminal?: { label: string; state: string; stamp: string; exit?: number }[];
  recent: DeskAction[];
  words: Record<string, string>;
  edit?: DeskEdit;
  product?: {
    format: string;
    paper: boolean;
    triangles: number;
    width: number;
    height: number;
  };
};
export type WallData = {
  wall: true;
  lang: Language;
  words: Record<string, string>;
  seats: Array<Partial<DeskData> | null>;
};
