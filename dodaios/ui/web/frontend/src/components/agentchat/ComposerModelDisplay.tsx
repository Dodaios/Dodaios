import type { ReactNode } from "react";
import { useVoiceMode } from "@/hooks/useVoiceMode";

export function ComposerModelDisplay({ active, children }: { active: boolean; children: ReactNode }) {
  return (
    <div className="composer-chat-brain" data-testid="composer-brain">
      {active ? <ConnectedCallModel>{children}</ConnectedCallModel> : children}
    </div>
  );
}

function ConnectedCallModel({ children }: { children: ReactNode }) {
  const { sessionActive, activeSessionModel, activeSessionProvider } = useVoiceMode();
  const label = activeSessionModel || activeSessionProvider;
  return sessionActive && label
    ? <span role="status" title={label} className="max-w-[220px] truncate text-xs">{label}</span>
    : children;
}
