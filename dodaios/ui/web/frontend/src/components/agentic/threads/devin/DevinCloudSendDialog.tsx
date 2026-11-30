import { useState } from "react";

import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import type { DevinCloudState } from "@/lib/devinApi";
import { DevinDialogFrame } from "./DevinDialogFrame";

/** The one question before a message goes to Devin Cloud. */
export function DevinCloudSendDialog({ cloud, stale, onSend, onHold }: {
  cloud: DevinCloudState;
  stale: boolean;
  onSend: (history: "send" | "omit") => void;
  onHold: () => void;
}) {
  const t = useT();
  const needsChoice = cloud.history_choice_required;
  // Nothing is chosen for the person: earlier turns leave only if they say so.
  const [choice, setChoice] = useState<"send" | "omit" | null>(null);
  const kept = needsChoice ? choice : cloud.history_choice || "send";
  return <DevinDialogFrame title={t("devin.cloud.title")} stale={stale} onHold={onHold}>
    <p className="text-muted-foreground">{t("devin.cloud.explain")}</p>
    {cloud.repository_warnings.length > 0 ? (
      <ul className="list-disc pl-5">
        {cloud.repository_warnings.map((warning) => <li key={warning}>{t(`devin.cloud.warnings.${warning}`)}</li>)}
      </ul>
    ) : null}
    {needsChoice ? (
      <fieldset className="grid gap-1">
        <legend className="mb-1">{t(cloud.may_still_be_working ? "devin.cloud.history_live" : "devin.cloud.history")}</legend>
        {(["send", "omit"] as const).map((value) => (
          <label key={value} className="flex items-center gap-2">
            <input type="radio" name="devin-history" checked={choice === value} onChange={() => setChoice(value)} />
            {t(value === "send" ? "devin.cloud.history_send" : "devin.cloud.history_omit")}
          </label>
        ))}
      </fieldset>
    ) : null}
    <p className="text-xs text-muted-foreground">{t("devin.cloud.handoff")}</p>
    <div className="flex flex-wrap justify-end gap-2">
      <Button variant="outline" size="sm" onClick={onHold}>{t("devin.cancel")}</Button>
      <Button size="sm" disabled={!kept} onClick={() => { if (kept) onSend(kept); }}>{t("devin.cloud.send")}</Button>
    </div>
  </DevinDialogFrame>;
}
