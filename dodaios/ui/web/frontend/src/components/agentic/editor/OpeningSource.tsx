import { Loader2 } from "lucide-react";
import { useEffect, useState } from "react";

import { QuickFileView } from "@/components/agentic/sidePanel/file/QuickFileView";
import { useT } from "@/i18n";
import { useCodeEditorStore, type EditorTab } from "@/store/codeEditor";
import { monacoApi } from "./editorModels";
import { openingText, peekCachedTextFile } from "./filePrefetch";

/** A fresh requested snapshot while the editor engine downloads, never a draft or a diff. */
export function OpeningSource({ tab, rendered }: { tab: EditorTab; rendered: boolean }) {
  const t = useT();
  const reveal = useCodeEditorStore(state => state.reveal);
  const file = useCodeEditorStore(state => state.files[tab.fileKey]);
  const eligible = !monacoApi() && tab.mode === "edit" && file?.status === "loading" && !file.dirty && !rendered;
  const [text, setText] = useState<string | null>(null);
  useEffect(() => {
    if (!eligible) return;
    let current = true;
    void openingText(tab.workspaceId, tab.path)?.then(snapshot => {
      if (current && snapshot === peekCachedTextFile(tab.workspaceId, tab.path)?.value && !snapshot.binary && !snapshot.too_large) {
        setText(snapshot.text);
      }
    }, () => { /* The editor handles read failures. */ });
    return () => { current = false; };
  }, [tab.workspaceId, tab.path, eligible]);

  if (!eligible || text === null) {
    return (
      <p className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
        {t("code_editor.starting")}
      </p>
    );
  }
  return <QuickFileView path={tab.path} text={text} hunks={null}
    line={reveal?.fileKey === tab.fileKey ? reveal.line : undefined} label={t("code_editor.loading")} />;
}
