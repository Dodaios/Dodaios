import type { StatusLightData } from "@/components/layout/statusLightStore";

export interface ProviderTrouble {
  headline: string;
  detail: string;
}

const KNOWN_TROUBLE_CLASSES = new Set(["quota", "auth", "model_unavailable"]);
const FINDING_STATUS_CLASS: Record<string, string> = {
  bad_key: "auth",
  no_credits: "quota",
  model_unavailable: "model_unavailable",
};

/** Resolve the active trouble/finding banner for a provider matcher, skipping passing rate limits. */
export function resolveProviderTrouble(
  light: StatusLightData | null,
  matches: (providerId: string) => boolean,
  t: (key: string) => string,
): ProviderTrouble | null {
  if (!light) return null;
  const seat = light.trouble.find((item) => item.class !== "rate_limit" && matches(item.provider));
  if (seat) {
    const cls = KNOWN_TROUBLE_CLASSES.has(seat.class) ? seat.class : "other";
    return {
      headline: t(`rail_notice.provider_${cls}`),
      detail: [seat.account, seat.reason].filter(Boolean).join(" · "),
    };
  }
  const finding = light.findings.find((item) => {
    const pid = item.provider_id || item.provider || "";
    return Boolean(pid) && matches(pid);
  });
  if (finding) {
    const cls = FINDING_STATUS_CLASS[finding.status ?? ""] ?? "other";
    return {
      headline: t(`rail_notice.provider_${cls}`),
      detail: finding.title,
    };
  }
  return null;
}
