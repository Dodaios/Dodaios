import * as Dialog from "@radix-ui/react-dialog";
import { useEffect, useRef, useState } from "react";
import type { Say } from "@/components/factory/line/plateArt";
import type { AlpineOutput as Output } from "./evidence";
import { AlpineOutput } from "./AlpineOutput";
import { resolveReceipt, type ReceiptRequest, type ReceiptResult } from "./archiveReceipt";

export function ReceiptViewer({ receipt, say, onClose, onVerified }: {
  receipt: ReceiptRequest; say: Say; onClose: () => void; onVerified?: (output: Output) => void;
}) {
  const [settled, setSettled] = useState<{ receipt: ReceiptRequest; reply: ReceiptResult } | null>(null);
  const result = settled?.receipt === receipt ? settled.reply : null;
  const [attempt, setAttempt] = useState(0);
  const verified = useRef(onVerified);
  verified.current = onVerified;
  useEffect(() => {
    if (navigator.onLine === false) {
      setSettled({ receipt, reply: { status: "offline" } });
      return;
    }
    const controller = new AbortController();
    void resolveReceipt(receipt, controller.signal).then(reply => {
      if (controller.signal.aborted) return;
      setSettled({ receipt, reply });
      if (reply.status === "available") verified.current?.(reply.output);
    });
    return () => controller.abort();
  }, [receipt, attempt]);
  function retry() { setSettled(null); setAttempt(value => value + 1); }
  useEffect(() => {
    function recheck() { if (!document.hidden) retry(); }
    window.addEventListener("offline", recheck);
    window.addEventListener("online", recheck);
    document.addEventListener("visibilitychange", recheck);
    return () => {
      window.removeEventListener("offline", recheck);
      window.removeEventListener("online", recheck);
      document.removeEventListener("visibilitychange", recheck);
    };
  }, []);
  if (result?.status === "available") return <AlpineOutput output={result.output} say={say} onClose={onClose}/>;
  return <Dialog.Root open onOpenChange={open => { if (!open) onClose(); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-[80] bg-black/70"/>
      <Dialog.Content className="fixed left-1/2 top-1/2 z-[81] w-[min(28rem,92vw)] -translate-x-1/2 -translate-y-1/2 rounded-xl border border-slate-500 bg-slate-950 p-5 text-slate-100">
        <Dialog.Title className="font-semibold">{say("alpine.open")}</Dialog.Title>
        <Dialog.Description role="status" className="my-3">{say(!result ? "viewer.loading" :
          result.status === "offline" ? "alpine.offline" : "alpine.receipt_unavailable")}</Dialog.Description>
        <div className="flex gap-3">
          {result && <button onClick={retry}>{say("alpine.reconnect")}</button>}
          <Dialog.Close>{say("viewer.close")}</Dialog.Close>
        </div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
