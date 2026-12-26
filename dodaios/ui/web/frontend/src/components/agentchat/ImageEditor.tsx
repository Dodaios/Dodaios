import * as Dialog from "@radix-ui/react-dialog";
import { LoaderCircle, Minus, Plus, Scan, Send, Trash2, Undo2 } from "lucide-react";
import { useEffect, useRef, useState, type PointerEvent } from "react";
import { useT } from "@/i18n";
import { allowsReferences, editRequest, guideFile, region, relativePoint, submitEdit,
  type EditTarget, type Mark, type Point, type Region } from "./imageEdits";

const tool = "inline-flex items-center gap-1.5 rounded-lg p-2 hover:bg-muted disabled:opacity-40";

function box({ left, top, right, bottom }: Region) {
  return { left: left * 100 + "%", top: top * 100 + "%", width: (right - left) * 100 + "%", height: (bottom - top) * 100 + "%" };
}

export default function ImageEditor({ src, label, target }: { src: string; label: string; target: EditTarget }) {
  const t = useT();
  const [marks, setMarks] = useState<Mark[]>([]);
  const [ratio, setRatio] = useState(1);
  const [zoom, setZoom] = useState(1);
  const [active, select] = useState(-1);
  const [drag, setDrag] = useState<Region>();
  const [source, setSource] = useState<{ file: File; url: string }>();
  const [failed, setFailed] = useState(false);
  const [status, setStatus] = useState<"idle" | "sending" | "error">("idle");
  const image = useRef<HTMLImageElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const close = useRef<HTMLButtonElement>(null);
  const start = useRef<Point | null>(null);
  const lifetime = useRef<AbortController | null>(null);
  const busy = status === "sending";
  const supported = allowsReferences(target);

  useEffect(() => {
    const controller = new AbortController();
    lifetime.current = controller;
    let url = "";
    async function load() {
      const response = await fetch(src, { signal: controller.signal, redirect: "error", mode: "same-origin" });
      if (!response.ok) throw new Error(String(response.status));
      const blob = await response.blob();
      if (controller.signal.aborted) return;
      const ext = /^image\/(png|jpeg|webp)$/.exec(blob.type)?.[1];
      if (!ext) return setFailed(true);
      url = URL.createObjectURL(blob);
      setSource({ file: new File([blob], "original." + ext, { type: blob.type }), url });
    }
    void load().catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => { controller.abort(); if (url) URL.revokeObjectURL(url); };
  }, [src]);

  function focus(index: number) {
    select(index);
    requestAnimationFrame(() => list.current?.querySelectorAll("textarea")[index]?.focus({ preventScroll: false }));
  }

  function remove(index: number) {
    setMarks(marks.filter((_, i) => i !== index));
    select(-1);
  }

  function point(e: PointerEvent<HTMLDivElement>) {
    return relativePoint(e.currentTarget.getBoundingClientRect(), e.clientX, e.clientY);
  }

  async function send() {
    const signal = lifetime.current?.signal;
    const img = image.current;
    if (!img || !source || !signal || busy) return;
    setStatus("sending");
    try {
      const text = editRequest(t("chat_media.edit_prompt"), marks, img.naturalWidth, img.naturalHeight);
      const ok = await submitEdit(target, [source.file, await guideFile(img, marks)], text, signal);
      if (ok) close.current?.click();
      else setStatus("error");
    } catch {
      setStatus("error");
    }
  }

  if (failed || !supported) return <div className="min-w-0">
    <img src={src} alt={label} className="mx-auto max-h-[60vh] max-w-full object-contain" />
    <p role="alert" className="mt-3 max-w-md text-sm">{t(failed ? "chat_media.edit_format" : "chat_media.edit_unsupported")}</p>
  </div>;

  return <div className="grid min-w-0 gap-4 md:grid-cols-[minmax(0,1fr)_17rem]" style={{ width: "min(81vw, 1180px)" }}>
    <div className="flex min-w-0 flex-col gap-2">
      <div className="flex h-[38vh] [container-type:size] overflow-auto overscroll-contain rounded-xl bg-muted/50 md:h-[60vh]">
        {!source ? <span className="m-auto" role="status">{t("common.loading")}</span> :
          <div className="relative m-auto shrink-0 cursor-crosshair touch-none select-none"
            data-testid="image-edit-stage"
            onPointerDown={e => {
              if (busy || !e.isPrimary || e.button !== 0) return;
              e.currentTarget.setPointerCapture(e.pointerId);
              start.current = point(e);
            }}
            onPointerMove={e => {
              if (start.current && e.currentTarget.hasPointerCapture(e.pointerId)) setDrag(region(start.current, point(e)));
            }}
            onLostPointerCapture={() => { start.current = null; setDrag(undefined); }}
            onPointerUp={e => {
              if (!start.current || !e.currentTarget.hasPointerCapture(e.pointerId)) return;
              const area = region(start.current, point(e));
              if (area.right - area.left < .003 || area.bottom - area.top < .003) return;
              setMarks([...marks, { ...area, comment: "" }]);
              focus(marks.length);
            }}>
            <img ref={image} alt={label} src={source.url} draggable={false} onError={() => setFailed(true)}
              onLoad={({ currentTarget }) => setRatio(currentTarget.naturalWidth / currentTarget.naturalHeight)}
              className="pointer-events-none block rounded-lg"
              style={{ maxWidth: "none", width: `min(${zoom * 100}cqw, ${zoom * 100 * ratio}cqh)` }} />
            {marks.map((mark, i) => <button key={i} type="button" aria-label={t("chat_media.edit_comment") + " " + (i + 1)}
              onPointerDown={e => e.stopPropagation()} onClick={() => focus(i)}
              className={`absolute border-2 border-blue-600 ring-1 ring-white ${active === i ? "bg-blue-500/25" : "bg-blue-500/5"}`}
              style={box(mark)}>
              <span className="absolute left-0 top-0 grid h-6 w-6 place-items-center rounded-br-lg bg-blue-600 text-xs font-bold text-white">{i + 1}</span>
            </button>)}
            {drag && <span className="pointer-events-none absolute border-2 border-blue-600 bg-blue-500/20 ring-1 ring-white" style={box(drag)} />}
          </div>}
      </div>
      <div className="mx-auto flex items-center gap-1 rounded-xl border border-border px-1 text-xs">
        <button type="button" className={tool} aria-label="−" disabled={zoom <= 1} onClick={() => setZoom(zoom - .5)}><Minus size={16}/></button>
        <button type="button" className={tool} title={t("chat_media.zoom_fit")} onClick={() => setZoom(1)}><Scan size={16}/>{zoom * 100}%</button>
        <button type="button" className={tool} aria-label="+" title={t("chat_media.zoom_in")} disabled={zoom >= 4} onClick={() => setZoom(zoom + .5)}><Plus size={16}/></button>
        <button type="button" className={tool} disabled={!marks.length || busy} onClick={() => remove(marks.length - 1)}><Undo2 size={16}/>{t("chat_media.edit_undo")}</button>
      </div>
    </div>
    <div className="flex min-h-0 flex-col gap-3 text-sm md:h-[calc(60vh+3rem)]">
      <strong>{t("chat_media.edit_title")}</strong>
      <p className="text-muted-foreground">{t("chat_media.edit_hint")}</p>
      <div ref={list} className="flex max-h-40 flex-col gap-3 overflow-auto p-1 md:max-h-none md:flex-1">
        {marks.map((mark, i) => <div key={i} className="flex items-start gap-2">
          <span className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-blue-600 text-xs font-bold text-white">{i + 1}</span>
          <textarea aria-label={t("chat_media.edit_comment") + " " + (i + 1)} placeholder={t("chat_media.edit_comment")}
            className="min-w-0 flex-1 resize-none rounded-lg border border-border bg-muted/40 p-2 focus:ring-2 focus:ring-blue-500"
            rows={3} disabled={busy} value={mark.comment} onFocus={() => select(i)}
            onChange={e => setMarks(marks.map((m, j) => i === j ? { ...m, comment: e.target.value } : m))} />
          <button type="button" className={tool} disabled={busy} aria-label={t("chat_media.edit_remove") + " " + (i + 1)} onClick={() => remove(i)}><Trash2 size={15}/></button>
        </div>)}
      </div>
      {status === "error" && <p role="alert" className="text-destructive">{t("chat_media.edit_error")}</p>}
      <p className="text-xs text-muted-foreground">{t("chat_media.edit_note")}</p>
      <button type="button" data-testid="image-edit-send" onClick={send} disabled={busy || !marks.length || marks.some(m => !m.comment.trim())}
        className="flex items-center justify-center gap-2 rounded-xl bg-foreground p-3 font-medium text-background disabled:opacity-40">
        {busy ? <LoaderCircle className="animate-spin" size={16}/> : <Send size={16}/>}
        {t(busy ? "chat_media.edit_sending" : "chat_media.edit_send")}
      </button>
      <Dialog.Close ref={close} className="hidden" />
    </div>
  </div>;
}
