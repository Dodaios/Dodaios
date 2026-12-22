/** The editor of a nearby desk on the shared sheet. It has the proportions of
 * the real one and plays the same keys, without a second code engine. */
import { FileTypeIcon } from "@/components/agentic/sidePanel/explorer/FileTypeIcon";
import type { LiveDesk, LiveEdit } from "./contract";
import { elapsed, liveUntil, pageAt, pageId, pageOf, usePlayback } from "./playback";

const ROWS = 21;
const TOKENS =
  /(\/\/.*|#(?![\w-]*[;{]).*|<!--.*)|("[^"]*"?|'[^']*'?|`[^`]*`?)|\b(async|await|break|case|class|const|def|elif|else|export|except|extends|false|False|finally|fn|for|from|function|if|import|in|interface|let|None|new|not|null|of|pub|raise|return|self|static|struct|switch|this|throw|true|True|try|type|var|void|while|with|yield)\b|(\b\d[\d._]*\b)/g;

function Code({ text }: { text: string }) {
  const parts = [];
  let last = 0;
  for (const match of text.matchAll(TOKENS)) {
    if (match.index > last) parts.push(text.slice(last, match.index));
    const tone = match[1] ? "#7d8590" : match[2] ? "#a5d6a7" : match[3] ? "#c792ea" : "#f2b27a";
    parts.push(
      <span key={match.index} style={{ color: tone }}>
        {match[0]}
      </span>,
    );
    last = match.index + match[0].length;
  }
  parts.push(text.slice(last));
  return <>{parts}</>;
}

export function MiniEditor({ live }: { live: LiveDesk }) {
  const id = usePlayback(
    () => pageOf(live)?.id ?? "",
    (value) => value,
    liveUntil(live),
  );
  const edit = pageOf(live);
  return edit ? (
    <Sheet key={id} live={live} edit={edit} />
  ) : (
    <div data-testid="mini-editor" className="h-full bg-background" />
  );
}

function Sheet({ live, edit }: { live: LiveDesk; edit: LiveEdit }) {
  const page = usePlayback(
    () => pageAt(edit, live.moves, elapsed(edit.start)),
    pageId,
    liveUntil(live),
  );
  const rows = page.source.split("\n");
  const caret = page.source.slice(0, page.caret);
  const row = caret.split("\n").length - 1;
  const column = caret.length - caret.lastIndexOf("\n") - 1;
  const top = Math.max(0, Math.min(row - ROWS + 6, rows.length - ROWS));
  return (
    <div data-testid="mini-editor" className="flex h-full min-h-0 flex-col bg-background">
      <div className="flex h-10 shrink-0 items-center border-b border-border px-2">
        <span className="flex h-7 items-center gap-1.5 rounded-md bg-secondary px-2.5 text-[13px]">
          <FileTypeIcon path={edit.name} />
          {edit.name}
          {page.dirty && <span className="h-1.5 w-1.5 rounded-full bg-foreground/70" />}
        </span>
      </div>
      <div className="min-h-0 flex-1 overflow-hidden pt-9 font-mono text-[19px] leading-[27px]">
        {rows.slice(top, top + ROWS).map((text, i) => (
          <div key={i} className="flex h-[27px] whitespace-pre">
            <span className="w-20 shrink-0 pr-5 text-right text-muted-foreground/60">
              {page.numbers[top + i] || ""}
            </span>
            {top + i === row ? (
              <span className="flex-1 bg-foreground/[0.06]">
                <Code text={text.slice(0, column)} />
                <span className="inline-block h-6 w-[3px] translate-y-[5px] bg-foreground" />
                <span data-ghost="">{page.ghost}</span>
                <Code text={text.slice(column)} />
              </span>
            ) : (
              <span>
                <Code text={text} />
              </span>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
