import { lazy, Suspense } from "react";
import type { NoticeItem } from "./chatNotice";

const SeniorNotice = lazy(() => import("../agentic/SeniorNotice"));

export function DelegationNotice({ item }: { item: NoticeItem }) {
  return <Suspense fallback={null}><SeniorNotice item={item} /></Suspense>;
}
