import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { DevinDialogFrame } from "./DevinDialogFrame";

/** Before Devin starts in a folder that brings its own Devin settings. */
export function DevinFolderTrustDialog({ folder, stale, onTrust, onHold }: {
  folder: string;
  stale: boolean;
  onTrust: () => void;
  onHold: () => void;
}) {
  const t = useT();
  return <DevinDialogFrame title={t("devin.trust.title")} stale={stale} onHold={onHold}>
    <p className="break-all font-mono text-xs">{folder}</p>
    <p className="text-muted-foreground">{t("devin.trust.explain")}</p>
    <div className="flex flex-wrap justify-end gap-2">
      <Button variant="outline" size="sm" onClick={onHold}>{t("devin.cancel")}</Button>
      <Button size="sm" onClick={onTrust}>{t("devin.trust.accept")}</Button>
    </div>
  </DevinDialogFrame>;
}
