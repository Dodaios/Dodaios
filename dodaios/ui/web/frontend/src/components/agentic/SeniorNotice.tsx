import { memo, useEffect } from "react";
import type { NoticeItem } from "../agentchat/reduce";
import { loadDeferredLocalePartition, useT, useUiLanguage } from "@/i18n";
import { DriftNoticePill } from "./DriftNoticePill";
import { PushbackCard } from "./PushbackCard";
import { RetryBadge, SeniorHandoffCard } from "./SeniorHandoffCard";
import { seniorNotice } from "./seniorNoticeData";

export default memo(function SeniorNotice({ item }: { item: NoticeItem }) {
  const t = useT();
  const lang = useUiLanguage();
  useEffect(() => { void loadDeferredLocalePartition("ide", lang); }, [lang]);
  if (t("agentic_senior.changed") === "agentic_senior.changed") return null;
  const { data } = seniorNotice.safeParse(item.data);
  return (
    <div data-message-id={item.id} data-testid={item.kind}
      className="mx-auto my-2 w-full min-w-0 max-w-xl text-sm leading-5 text-foreground [overflow-wrap:anywhere]">
      {!data && <p className="text-muted-foreground">{t("agentic_senior.unreadable")}</p>}
      {data?.kind === "pushback_warning" && <PushbackCard warning={data} />}
      {data?.kind === "drift_detected" && <DriftNoticePill drift={data} resolved={!!item.resolved} />}
      {data?.kind === "follow_up_sent" && <RetryBadge step={data} outcome={item.resolved} />}
      {data?.kind === "senior_handoff" && <SeniorHandoffCard summary={data} />}
    </div>
  );
});
