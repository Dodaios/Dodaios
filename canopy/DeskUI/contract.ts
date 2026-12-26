/** The same redacted projection used by the physical workstation in UE. */
export type Language = "de" | "en" | "es" | "pt" | "zh";
/** A timeline in milliseconds after the studio time in "start". */
export type Timed = {
  id: string;
  start: number;
  /** Enter in a shell, or the save in an editor. */
  commit: number;
  end: number;
  /** Moment, block and how many units of its text are visible from then on. */
  keys: [number, number, number][];
  /** A grey suggestion from, until Tab accepts it, block and accepted length. */
  ghosts: [number, number, number, number][];
};
export type Hunk = {
  /** First line number. Zero is unknown and -1 continues the block above. */
  line: number;
  old: string;
  text: string;
  at: number;
  remove: number;
  /** The whole block disappears. */
  drop: boolean;
};
/** One editor page. A file that a step only opens has no keys. */
export type LiveEdit = Timed & {
  name: string;
  operation: string;
  state: string;
  partial: boolean;
  hunks: Hunk[];
};
export type ShellLine = { text: string; state: string; exit?: number };
/** From, to, place, block, offset and button. Place 0 is the editor, 1 the
 * shell, 2 the search field and 3 a file. Button 1 clicks, 2 starts a drag
 * and 3 ends it. */
export type Move = [number, number, number, number, number, number];
export type LiveDesk = {
  edit?: LiveEdit;
  step?: Timed & ShellLine & { kind: "command" | "find" | "open"; view?: LiveEdit };
  shell: ShellLine[];
  search: string;
  opened: string;
  paths?: string[];
  start?: number;
  moves: Move[];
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
  live?: LiveDesk;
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
