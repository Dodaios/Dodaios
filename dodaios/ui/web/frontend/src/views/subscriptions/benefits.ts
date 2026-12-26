/**
 * What the AI plans include besides the chat, as the providers' own pages
 * state it (checked 2026-12-26). Texts live in `locales/subscriptions`.
 * A benefit with an end date leaves the page by itself.
 */
export interface Benefit {
  id: string;
  /** Plan names as the provider writes them; never translated. */
  plans: string;
  url: string;
  /** Last day it is offered (local date, YYYY-MM-DD). */
  endsOn?: string;
  /** Has a `<id>_warning` text. */
  warning?: boolean;
}

export interface PlanFamily {
  id: "google" | "chatgpt" | "claude";
  name: string;
  /** For the provider's mark. */
  logo: string;
  /** The account registry's platform that holds this plan's sign-in. */
  platform: string;
  benefits: readonly Benefit[];
}

export const PLAN_FAMILIES: readonly PlanFamily[] = [
  {
    id: "google",
    name: "Google AI",
    logo: "gemini",
    platform: "antigravity",
    benefits: [
      {
        id: "google_credits",
        plans: "Pro, Ultra",
        url: "https://developers.google.com/profile/help/benefits",
      },
      {
        id: "google_other_agents",
        plans: "Ultra",
        url: "https://aistudio.google.com/docs/google-ai-plan-in-other-apps",
        endsOn: "2027-01-09",
        warning: true,
      },
      {
        id: "google_automations",
        plans: "Pro, Ultra",
        url: "https://antigravity.google/docs/remote-agents/",
      },
    ],
  },
  {
    id: "chatgpt",
    name: "ChatGPT",
    logo: "openai",
    platform: "codex",
    benefits: [
      {
        id: "chatgpt_cloud",
        plans: "Plus, Pro",
        url: "https://learn.chatgpt.com/docs/environments/cloud-environments",
      },
      {
        id: "chatgpt_review",
        plans: "Plus, Pro",
        url: "https://learn.chatgpt.com/docs/third-party/github",
      },
      {
        id: "chatgpt_images",
        plans: "Plus, Pro",
        url: "https://developers.openai.com/codex/pricing",
      },
    ],
  },
  {
    id: "claude",
    name: "Claude",
    logo: "claude",
    platform: "claude",
    benefits: [
      {
        id: "claude_credits",
        plans: "Max, Ultra",
        url: "https://support.claude.com/en/articles/17154008-monthly-api-credits-for-max-ultra-and-team-plans",
      },
      {
        id: "claude_cloud",
        plans: "Pro, Max, Ultra",
        url: "https://code.claude.com/docs/en/web-quickstart",
      },
    ],
  },
];

/** The local day after `endsOn` began. */
export function hasEnded(benefit: Benefit, now: Date): boolean {
  if (!benefit.endsOn) return false;
  const [year, month, day] = benefit.endsOn.split("-").map(Number);
  return now >= new Date(year, month - 1, day + 1);
}

/** What the person marked as used, on this device only. */
const STORAGE_KEY = "ui.subscriptionBenefits.v1";

export function readUsed(): string[] {
  try {
    const stored: unknown = JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "[]");
    return Array.isArray(stored) ? stored.filter((id): id is string => typeof id === "string") : [];
  } catch {
    // Blocked or damaged storage: nothing is marked.
    return [];
  }
}

export function writeUsed(ids: readonly string[]): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(ids));
  } catch {
    // Storage blocked: the switch still holds until the page closes.
  }
}
