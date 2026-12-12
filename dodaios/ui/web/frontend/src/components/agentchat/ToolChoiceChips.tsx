import { Fragment, useState, type CSSProperties } from "react";
import { Reply, X } from "lucide-react";
import { NodeRequestChip, splitNodeRequest } from "@/components/nodes/NodeRequestChip";
import { useT } from "@/i18n";
import type { ToolChoice } from "./toolChoices";
import { splitMessageChips } from "./composerChips";
import { replyPreviewText, splitReplyQuote } from "./replyQuote";
import { toolIdentity, toolIdentityStyle } from "./toolIdentity";
import "./toolIdentity.css";

export function ToolChoiceIcon({ row, size = 20 }: { row: ToolChoice; size?: number }) {
  const { logo, mark, Glyph } = toolIdentity(row);
  const [failedLogo, setFailedLogo] = useState<string | null>(null);
  return (
    <span
      className="tool-choice-icon"
      style={{ width: size, height: size }}
      aria-hidden
    >
      {logo && failedLogo !== logo ? (
        mark === "mono" ? (
          <span
            data-logo={logo}
            className="tool-choice-mask"
            style={{ "--tool-logo": `url("${logo}")` } as CSSProperties}
          />
        ) : (
          <img src={logo} alt="" onError={() => setFailedLogo(logo)} />
        )
      ) : (
        <Glyph width={size} height={size} strokeWidth={1.65} />
      )}
    </span>
  );
}

export function ToolChoiceChip({
  row,
  onRemove,
}: {
  row: ToolChoice;
  onRemove?: (id: string) => void;
}) {
  const t = useT();
  return (
    <span
      className="tool-identity tool-choice-chip"
      style={toolIdentityStyle(row)}
      data-brand={toolIdentity(row).key ?? row.category}
      data-tool-id={row.id}
      data-editable={Boolean(onRemove)}
      title={row.description || row.label}
    >
      <ToolChoiceIcon row={row} size={16} />
      <span className="truncate">{row.label}</span>
      {onRemove && (
        <button
          type="button"
          onClick={() => onRemove(row.id)}
          aria-label={`${t("chat_tools.remove")} ${row.label}`}
          className="ml-0.5 inline-flex h-5 w-5 items-center justify-center rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-current"
        >
          <X className="h-3 w-3" aria-hidden />
        </button>
      )}
    </span>
  );
}

export function ToolChoiceChips({
  items,
  onRemove,
}: {
  items: ToolChoice[];
  onRemove?: (id: string) => void;
}) {
  if (!items.length) return null;
  return (
    <div
      className="tool-choice-list"
      data-editable={Boolean(onRemove)}
      data-testid="tool-choice-chips"
    >
      {items.map((row, index) => (
        <ToolChoiceChip key={`${row.id}:${index}`} row={row} onRemove={onRemove} />
      ))}
    </div>
  );
}

/**
 * A stored sentence with `@gmail` tags drawn as brand pills in the same line.
 * A node asked for from the chat ("New" in the Nodes library) starts with its
 * type chip, drawn on a line of its own above the words.
 */
export function MessageWithChips({ text, choices }: { text: string; choices: ToolChoice[] }) {
  const replyQuote = splitReplyQuote(text);
  const body = replyQuote ? replyQuote.text : text;
  const nodeAsk = splitNodeRequest(body);
  const parts = splitMessageChips(nodeAsk ? nodeAsk.text : body, choices);
  if (!parts.length && !nodeAsk && !replyQuote) return null;
  return (
    <span data-testid="tool-choice-chips" data-editable="false" className="whitespace-pre-wrap">
      {replyQuote && (
        <span
          data-testid="user-reply-quote"
          className="mb-1.5 flex items-start gap-1.5 rounded-lg border-l-2 border-current/45 bg-current/[0.08] px-2.5 py-1 text-xs leading-snug opacity-85"
        >
          <Reply className="mt-0.5 h-3 w-3 shrink-0 opacity-75" strokeWidth={1.85} aria-hidden />
          <span className="line-clamp-2 min-w-0">{replyPreviewText(replyQuote.quote, 180)}</span>
        </span>
      )}
      {nodeAsk && (
        <span className="mb-1.5 flex">
          <NodeRequestChip type={nodeAsk.type} />
        </span>
      )}
      {parts.map((part, index) =>
        part.type === "text" ? (
          <Fragment key={index}>{part.text}</Fragment>
        ) : (
          <ToolChoiceChip key={`${part.row.id}:${index}`} row={part.row} />
        ),
      )}
    </span>
  );
}
