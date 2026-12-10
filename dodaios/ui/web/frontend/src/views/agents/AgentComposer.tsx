import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { ArrowUp, Paperclip, X } from "lucide-react";
import { fill, useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import type { AgentSummary, ArtifactEntry, SessionState } from "@/lib/agentsApi";
import { cn } from "@/lib/utils";
import {
  clearSessionDraft,
  formatBytes,
  readSessionDraft,
  tr,
  writeSessionDraft,
} from "./agentsFormat";

export type ComposerQuickCommand = "pause" | "resume" | "steer" | "inspect";

interface QuickCommandItem {
  id: ComposerQuickCommand;
  command: string;
  descKey: string;
  descFallback: string;
  takesArg?: boolean;
}

const QUICK_COMMANDS: readonly QuickCommandItem[] = [
  { id: "pause", command: "/pause", descKey: "agents.composer.cmd_pause", descFallback: "Pause the active run" },
  {
    id: "resume",
    command: "/resume",
    descKey: "agents.composer.cmd_resume",
    descFallback: "Resume a paused or exhausted run",
  },
  {
    id: "steer",
    command: "/steer",
    descKey: "agents.composer.cmd_steer",
    descFallback: "Queue mid-run guidance",
    takesArg: true,
  },
  {
    id: "inspect",
    command: "/inspect",
    descKey: "agents.composer.cmd_inspect",
    descFallback: "Open specification inspector",
  },
];

export interface AgentComposerProps {
  sessionId: string | null;
  sessionState: SessionState;
  agentName: string;
  agents: readonly AgentSummary[];
  currentAgentId: string;
  uploadedFiles: readonly ArtifactEntry[];
  sending?: boolean;
  onSendMessage: (text: string, attachments: string[]) => Promise<void>;
  onUploadAttachment: (file: File) => Promise<ArtifactEntry | null>;
  onQuickCommand: (command: ComposerQuickCommand, argument?: string) => Promise<void> | void;
}

export function AgentComposer({
  sessionId,
  sessionState,
  agentName,
  agents,
  currentAgentId,
  uploadedFiles,
  sending = false,
  onSendMessage,
  onUploadAttachment,
  onQuickCommand,
}: AgentComposerProps) {
  const t = useT();
  const [text, setText] = useState(() => readSessionDraft(sessionId));
  const [staged, setStaged] = useState<ArtifactEntry[]>([]);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [popoverIndex, setPopoverIndex] = useState(0);
  const [popoverDismissed, setPopoverDismissed] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    setText(readSessionDraft(sessionId));
    setStaged([]);
    setError(null);
    setPopoverDismissed(false);
  }, [sessionId]);

  const updateText = (next: string) => {
    setText(next);
    setPopoverDismissed(false);
    setPopoverIndex(0);
    writeSessionDraft(sessionId, next);
  };

  const slashMatches = useMemo(() => {
    if (popoverDismissed) return [];
    const trimmed = text.trimStart();
    if (!trimmed.startsWith("/") || trimmed.includes(" ")) return [];
    const query = trimmed.toLowerCase();
    return QUICK_COMMANDS.filter((item) => item.command.startsWith(query));
  }, [text, popoverDismissed]);

  const mentionQuery = useMemo(() => {
    if (popoverDismissed || slashMatches.length > 0) return null;
    const match = text.match(/(?:^|\s)@([^\s@]*)$/);
    return match ? match[1].toLowerCase() : null;
  }, [text, popoverDismissed, slashMatches.length]);

  const mentionOptions = useMemo(() => {
    if (mentionQuery === null) return [];
    const fileItems = uploadedFiles
      .filter((f) => f.name.toLowerCase().includes(mentionQuery))
      .map((f) => ({
        key: `file:${f.rel_path}`,
        label: f.name,
        token: `/session/${f.rel_path}`,
        detail: formatBytes(f.size),
      }));
    const peerItems = agents
      .filter((a) => a.id !== currentAgentId)
      .filter((a) => a.name.toLowerCase().includes(mentionQuery))
      .map((a) => ({
        key: `agent:${a.id}`,
        label: a.name,
        token: a.name.trim().replace(/\s+/g, "-").toLowerCase(),
        detail: a.description,
      }));
    return [...fileItems, ...peerItems].slice(0, 6);
  }, [agents, currentAgentId, uploadedFiles, mentionQuery]);

  const activePopover: "slash" | "mention" | null =
    slashMatches.length > 0 ? "slash" : mentionQuery !== null ? "mention" : null;

  const applySlashCommand = async (item: QuickCommandItem) => {
    if (item.takesArg) {
      updateText(`${item.command} `);
      setPopoverDismissed(true);
      textareaRef.current?.focus();
      return;
    }
    updateText("");
    clearSessionDraft(sessionId);
    setError(null);
    try {
      await onQuickCommand(item.id);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Command failed.");
    }
  };

  const applyMention = (token: string) => {
    const replaced = text.replace(/(^|\s)@([^\s@]*)$/, `$1@${token} `);
    updateText(replaced);
    setPopoverDismissed(true);
    textareaRef.current?.focus();
  };

  const handleFileChange = async (e: ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files;
    if (!files || files.length === 0) return;
    setUploading(true);
    setError(null);
    try {
      const uploaded: ArtifactEntry[] = [];
      for (const file of Array.from(files)) {
        const entry = await onUploadAttachment(file);
        if (entry) uploaded.push(entry);
      }
      if (uploaded.length > 0) {
        setStaged((prev) => [...prev, ...uploaded]);
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "File upload failed.");
    } finally {
      setUploading(false);
      e.target.value = "";
    }
  };

  const submitCurrent = async () => {
    const trimmed = text.trim();
    if ((!trimmed && staged.length === 0) || sending || uploading) return;
    setError(null);

    if (trimmed.startsWith("/")) {
      const [rawCmd, ...rest] = trimmed.split(/\s+/);
      const arg = rest.join(" ").trim();
      const matched = QUICK_COMMANDS.find((c) => c.command === rawCmd.toLowerCase());
      if (matched) {
        if (matched.id === "steer" && !arg) {
          setError(tr(t, "agents.composer.cmd_steer", "Queue mid-run guidance"));
          return;
        }
        try {
          await onQuickCommand(matched.id, arg || undefined);
          setText("");
          clearSessionDraft(sessionId);
        } catch (err: unknown) {
          setError(err instanceof Error ? err.message : "Command failed.");
        }
        return;
      }
    }

    const attachmentPaths = staged.map((item) => item.rel_path);
    try {
      await onSendMessage(trimmed, attachmentPaths);
      setText("");
      setStaged([]);
      clearSessionDraft(sessionId);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to send message.");
    }
  };

  const handleFormSubmit = (e: FormEvent) => {
    e.preventDefault();
    void submitCurrent();
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (activePopover) {
      const count = activePopover === "slash" ? slashMatches.length : mentionOptions.length;
      if (e.key === "Escape") {
        e.preventDefault();
        setPopoverDismissed(true);
        return;
      }
      if (count > 0) {
        if (e.key === "ArrowDown") {
          e.preventDefault();
          setPopoverIndex((prev) => (prev + 1) % count);
          return;
        }
        if (e.key === "ArrowUp") {
          e.preventDefault();
          setPopoverIndex((prev) => (prev - 1 + count) % count);
          return;
        }
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          if (activePopover === "slash") {
            const item = slashMatches[popoverIndex] ?? slashMatches[0];
            if (item) void applySlashCommand(item);
          } else {
            const opt = mentionOptions[popoverIndex] ?? mentionOptions[0];
            if (opt) applyMention(opt.token);
          }
          return;
        }
      }
    }

    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void submitCurrent();
    }
  };

  const placeholder = agentName
    ? fill(
        tr(t, "agents.composer.placeholder", "Message {agent}... (/ for commands, @ for files)"),
        { agent: agentName },
      )
    : tr(t, "agents.composer.placeholder_generic", "Message agent... (/ for commands, @ for files)");

  const canSend = (text.trim().length > 0 || staged.length > 0) && !sending && !uploading;

  return (
    <div className="shrink-0 border-t border-border bg-background px-5 py-3">
      <div className="relative mx-auto w-full max-w-reading">
        {activePopover === "slash" && (
          <div
            role="listbox"
            aria-label={tr(t, "agents.composer.commands_heading", "Commands")}
            data-testid="composer-slash-popover"
            className="absolute bottom-full left-0 right-0 z-20 mb-2 rounded-lg border border-border-strong bg-popover p-1.5 shadow-float"
          >
            {slashMatches.map((item, index) => (
              <button
                key={item.id}
                type="button"
                role="option"
                aria-selected={index === popoverIndex}
                onClick={() => void applySlashCommand(item)}
                className={cn(
                  "flex w-full items-center justify-between gap-3 rounded-md px-2.5 py-1.5 text-left text-sm transition-colors duration-fast",
                  index === popoverIndex
                    ? "bg-secondary text-foreground-strong"
                    : "text-foreground hover:bg-secondary",
                )}
              >
                <code
                  className="font-mono text-xs font-medium text-foreground-strong"
                  style={{ fontVariantLigatures: "none" }}
                >
                  {item.command}
                </code>
                <span className="truncate text-xs text-muted-foreground">
                  {tr(t, item.descKey, item.descFallback)}
                </span>
              </button>
            ))}
          </div>
        )}

        {activePopover === "mention" && (
          <div
            role="listbox"
            aria-label={tr(
              t,
              "agents.composer.mentions_hint",
              "Reference staged files from /session/uploads/",
            )}
            data-testid="composer-mention-popover"
            className="absolute bottom-full left-0 right-0 z-20 mb-2 rounded-lg border border-border-strong bg-popover p-1.5 shadow-float"
          >
            {mentionOptions.length === 0 ? (
              <p className="px-2.5 py-1.5 text-xs text-muted-foreground">
                {tr(t, "agents.composer.no_uploads", "No files uploaded in this session yet.")}
              </p>
            ) : (
              mentionOptions.map((opt, index) => (
                <button
                  key={opt.key}
                  type="button"
                  role="option"
                  aria-selected={index === popoverIndex}
                  onClick={() => applyMention(opt.token)}
                  className={cn(
                    "flex w-full items-center justify-between gap-3 rounded-md px-2.5 py-1.5 text-left text-sm transition-colors duration-fast",
                    index === popoverIndex
                      ? "bg-secondary text-foreground-strong"
                      : "text-foreground hover:bg-secondary",
                  )}
                >
                  <span className="truncate font-medium">{opt.label}</span>
                  <span className="truncate text-xs text-muted-foreground tabular-nums">
                    {opt.detail}
                  </span>
                </button>
              ))
            )}
          </div>
        )}

        <form
          onSubmit={handleFormSubmit}
          className="rounded-2xl border border-border-strong bg-card p-3 shadow-rim"
        >
          {staged.length > 0 && (
            <div className="mb-2 flex flex-wrap gap-1.5" data-testid="composer-staged-uploads">
              {staged.map((item) => (
                <span
                  key={item.rel_path}
                  className="inline-flex items-center gap-1.5 rounded-full border border-border bg-secondary px-2.5 py-0.5 text-xs text-foreground"
                >
                  <span
                    className="max-w-[180px] truncate font-mono"
                    style={{ fontVariantLigatures: "none" }}
                  >
                    {item.name}
                  </span>
                  <span className="text-muted-foreground tabular-nums">
                    {formatBytes(item.size)}
                  </span>
                  <button
                    type="button"
                    onClick={() =>
                      setStaged((prev) => prev.filter((a) => a.rel_path !== item.rel_path))
                    }
                    aria-label={fill(
                      tr(t, "agents.composer.remove_attachment", "Remove {file}"),
                      { file: item.name },
                    )}
                    className="text-muted-foreground hover:text-foreground"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </span>
              ))}
            </div>
          )}

          <label htmlFor="agent-composer-input" className="sr-only">
            {placeholder}
          </label>
          <textarea
            ref={textareaRef}
            id="agent-composer-input"
            data-testid="agent-composer-input"
            rows={2}
            value={text}
            onChange={(e) => updateText(e.target.value)}
            onKeyDown={handleKeyDown}
            disabled={sending}
            placeholder={placeholder}
            className="w-full resize-none bg-transparent text-reading text-foreground placeholder:text-foreground-faint focus:outline-none"
          />

          {error && (
            <p role="alert" className="mt-1.5 text-xs text-destructive">
              {error}
            </p>
          )}

          <div className="mt-2 flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <input
                ref={fileInputRef}
                type="file"
                multiple
                onChange={(e) => void handleFileChange(e)}
                className="hidden"
                aria-hidden="true"
                tabIndex={-1}
              />
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={uploading}
                data-testid="composer-attach-btn"
                onClick={() => fileInputRef.current?.click()}
                aria-label={tr(t, "agents.composer.attach", "Attach file")}
              >
                <Paperclip className="h-4 w-4" />
                <span>
                  {uploading
                    ? tr(t, "agents.composer.uploading", "Uploading...")
                    : tr(t, "agents.composer.attach", "Attach file")}
                </span>
              </Button>
              <span className="text-xs text-muted-foreground">
                {sessionState === "running"
                  ? "/steer · /pause"
                  : "/pause · /resume · /steer · /inspect"}
              </span>
            </div>

            <Button type="submit" size="sm" disabled={!canSend} data-testid="composer-send-btn">
              <ArrowUp className="h-4 w-4" />
              <span>{tr(t, "agents.composer.send", "Send")}</span>
            </Button>
          </div>
        </form>
      </div>
    </div>
  );
}
