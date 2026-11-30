import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { useDevinGate } from "@/store/devinGate";
import { useEventStore } from "@/store/events";
import { DevinCloudSendDialog } from "./DevinCloudSendDialog";
import { DevinDialogFrame } from "./DevinDialogFrame";
import { DevinFolderTrustDialog } from "./DevinFolderTrustDialog";

/** Shows the question a Devin send is waiting on, wherever the send came from. */
export function DevinGateHost() {
  const t = useT();
  const question = useDevinGate((state) => state.question);
  if (!question) return null;
  const hold = () => question.answer(false);
  if (question.kind === "trust") {
    return <DevinFolderTrustDialog folder={question.folder} stale={question.stale} onTrust={() => question.answer("ok")} onHold={hold} />;
  }
  if (question.kind === "cloud") {
    return <DevinCloudSendDialog key={question.cloud.repository_check_digest} cloud={question.cloud} stale={question.stale} onSend={question.answer} onHold={hold} />;
  }
  return <DevinDialogFrame title={t("devin.sign_in.title")} stale={false} onHold={hold}>
    <p className="text-muted-foreground">{t("devin.sign_in.explain")}</p>
    <div className="flex flex-wrap justify-end gap-2">
      <Button variant="outline" size="sm" onClick={hold}>{t("devin.cancel")}</Button>
      <Button size="sm" onClick={() => { hold(); useEventStore.getState().setActiveSection("apikeys"); }}>{t("devin.sign_in.open")}</Button>
    </div>
  </DevinDialogFrame>;
}
