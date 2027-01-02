import type { editor as Monaco } from "monaco-editor/editor/editor.api";
import { useLayoutEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

/** Reserve space in the text, but keep the form out of Monaco's aria-hidden view zones. */
export function EditorCommentZone({
  editor,
  afterLineNumber,
  children,
}: {
  editor: Monaco.ICodeEditor;
  afterLineNumber: number;
  children: ReactNode;
}) {
  const [host, setHost] = useState<HTMLDivElement | null>(null);

  useLayoutEffect(() => {
    const node = document.createElement("div");
    node.className = "inset-x-0 flow-root pr-2";
    const widget: Monaco.IOverlayWidget = {
      getId: () => "file-line-comment",
      getDomNode: () => node,
      getPosition: () => null,
    };
    editor.addOverlayWidget(widget);
    setHost(node);
    return () => editor.removeOverlayWidget(widget);
  }, [editor]);

  useLayoutEffect(() => {
    if (!host) return;
    const height = host.offsetHeight;
    const zone: Monaco.IViewZone = {
      afterLineNumber,
      showInHiddenAreas: true, // A fold can hide the line immediately after the anchor.
      ordinal: 0, // Before any deleted lines anchored to the same line.
      domNode: document.createElement("div"),
      heightInPx: height,
      onDomNodeTop: (top) => { host.style.top = `${top}px`; },
    };
    let id: string;
    editor.changeViewZones((accessor) => { id = accessor.addZone(zone); });

    // Scroll only as far as needed to show the form together with its line.
    const bottom = editor.getBottomForLineNumber(afterLineNumber);
    const needed = bottom + height - editor.getLayoutInfo().height;
    if (needed > editor.getScrollTop()) {
      const lineHeight = editor.getLineHeightForPosition({ lineNumber: afterLineNumber, column: 1 });
      editor.setScrollTop(Math.min(needed, bottom - lineHeight));
    }
    editor.render();

    const observer = new ResizeObserver(() => {
      const height = host.offsetHeight;
      if (!height || height === zone.heightInPx) return;
      zone.heightInPx = height;
      editor.changeViewZones((accessor) => accessor.layoutZone(id));
    });
    observer.observe(host);
    return () => {
      observer.disconnect();
      editor.changeViewZones((accessor) => accessor.removeZone(id));
    };
  }, [editor, host, afterLineNumber]);

  return host && createPortal(children, host);
}
