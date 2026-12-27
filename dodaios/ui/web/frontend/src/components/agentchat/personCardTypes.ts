import type { LimitResumeInfo } from "@/lib/limitResumeApi";

/** One prepared answer on an agent's question card. */
export interface QuestionOption {
  label: string;
  description: string;
}

/** How a question is answered: one option, any number of them, or own words. */
export type QuestionKind = "single" | "multi" | "text";

/** One question of a card. Option 0 is the agent's recommendation when `recommendedCount` > 0. */
export interface QuestionItem {
  question: string;
  options: QuestionOption[];
  recommendationReason: string;
  /** `single` on older events. */
  kind: QuestionKind;
  /** The person may type their own answer (always true for `text`). */
  allowCustom: boolean;
  /** How many leading options are recommended: up to all but one for `multi`, else 1; 0 when none is. */
  recommendedCount: number;
}

/**
 * What one question resolved to. `source`: `person`, `timeout` (nobody
 * answered in time), `skipped` (the agent was left to decide), `declined`
 * (the person skipped this one question), `message` (answered from the chat
 * composer), `moved_on` (the person wrote about something else), `cancelled`,
 * `unattended`, or `closed` (the turn ended without an answer).
 */
export interface QuestionAnswerState {
  /** What the agent reads; a multi answer holds one label per line. */
  text: string;
  optionIndex: number | null;
  source: string;
  /** The picked options of a multi answer. */
  optionIndices?: number[];
}

/**
 * An agent's question card (dodaios/agent_chat/questions.py): a short series
 * the person answers one by one. Open questions take their recommendation
 * when nobody answers before `expiresMs`, which every answer pushes back.
 */
export interface QuestionState {
  questionId: string;
  /** The agent asking, for the card's title; empty on older events. */
  asker: string;
  questions: QuestionItem[];
  /** One slot per question; `null` while unanswered. */
  answers: (QuestionAnswerState | null)[];
  expiresMs: number | null;
  /** The card no longer takes answers (resolved, or the turn ended). */
  closed: boolean;
  /**
   * An end-of-turn card (dodaios/agent_chat/turn_prompts.py): the agent already
   * stopped, and the answers go to it as the next message. It stays open after
   * its turn ended and closes when the person starts another turn instead.
   */
  deferred?: boolean;
  /** Set on a usage-limit card (dodaios/agent_chat/limit_resume.py). */
  limitResume?: LimitResumeInfo;
}

/**
 * An agent's secure credential field (dodaios/agent_chat/credential_requests.py).
 * The person pastes a secret that goes straight to the agent's vault; no event
 * ever carries the value. `status` is `null` until the person saves or declines.
 * Older event logs can also contain `timeout` or `cancelled` resolutions.
 */
export interface CredentialState {
  requestId: string;
  asker: string;
  /**
   * `token`: one secret value. `login`: a website username and password
   * (society/login_tool.py). `plugin` / `cli`: connect a service
   * (society/connect_tool.py); then `env` is the plugin id or CLI name.
   */
  kind: CredentialKind;
  /** The sign-in page of a `login` card. */
  url: string;
  env: string;
  label: string;
  description: string;
  placeholder: string;
  replace: boolean;
  /** What a `token` field holds (`api_key`, `private_key` …); "" when the agent did not say. */
  secretKind: string;
  expiresMs: number | null;
  status: string | null;
}

export type CredentialKind = "token" | "login" | "plugin" | "cli";
