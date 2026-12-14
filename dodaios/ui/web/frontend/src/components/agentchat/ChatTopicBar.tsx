import { useEffect, useState, type FormEvent } from "react";
import { Check, MessageSquareText, Pencil, Plus, Tag, Trash2, X } from "lucide-react";

import { useT } from "@/i18n";
import type { ChatTopic } from "@/lib/chatTopicsApi";
import { cn } from "@/lib/utils";
import { sessionTopicsOf, useChatTopicsStore } from "@/store/chatTopics";

export interface ChatTopicBarProps {
  sessionId: string;
  currentProvider?: string;
  currentModel?: string;
  onApplyModel?: (provider: string, model: string) => void;
}

/**
 * Compact per-session topic branch filter, inline creator/renamer, and
 * "Final answers only" toggle that hides intermediate tool/thinking steps.
 */
export function ChatTopicBar({
  sessionId,
  currentProvider = "",
  currentModel = "",
  onApplyModel,
}: ChatTopicBarProps) {
  const t = useT();
  const bySession = useChatTopicsStore((s) => s.bySession);
  const finalAnswersOnly = useChatTopicsStore((s) => s.finalAnswersOnly);
  const loadSessionTopics = useChatTopicsStore((s) => s.loadSessionTopics);
  const createTopic = useChatTopicsStore((s) => s.createTopic);
  const renameTopic = useChatTopicsStore((s) => s.renameTopic);
  const deleteTopic = useChatTopicsStore((s) => s.deleteTopic);
  const selectTopic = useChatTopicsStore((s) => s.selectTopic);
  const toggleFinalAnswersOnly = useChatTopicsStore((s) => s.toggleFinalAnswersOnly);

  const { topics, activeTopicId } = sessionTopicsOf(bySession, sessionId);

  const [adding, setAdding] = useState(false);
  const [draftName, setDraftName] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    void loadSessionTopics(sessionId);
  }, [sessionId, loadSessionTopics]);

  const handleSelect = (topic: ChatTopic | null) => {
    selectTopic(sessionId, topic ? topic.topic_id : null);
    if (topic && onApplyModel && (topic.provider || topic.model)) {
      onApplyModel(topic.provider, topic.model);
    }
  };

  const handleCreate = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = draftName.trim();
    if (!trimmed || busy) return;
    setBusy(true);
    try {
      await createTopic(sessionId, {
        name: trimmed,
        provider: currentProvider,
        model: currentModel,
      });
      setDraftName("");
      setAdding(false);
    } catch {
      // Keep input open so the user can retry.
    } finally {
      setBusy(false);
    }
  };

  const handleRename = async (event: FormEvent, topicId: string) => {
    event.preventDefault();
    const trimmed = editName.trim();
    if (!trimmed || busy) return;
    setBusy(true);
    try {
      await renameTopic(sessionId, topicId, { name: trimmed });
      setEditingId(null);
      setEditName("");
    } catch {
      // Keep rename input open on transient error.
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      data-testid="chat-topic-bar"
      className="mx-auto flex w-full max-w-[720px] flex-wrap items-center justify-between gap-2 px-6 pb-1 pt-2 text-xs"
    >
      <div className="flex min-w-0 flex-wrap items-center gap-1.5" role="tablist" aria-label={t("agent_chat.topics_all")}>
        <button
          type="button"
          role="tab"
          aria-selected={activeTopicId === null}
          data-testid="topic-chip-all"
          onClick={() => handleSelect(null)}
          className={cn(
            "inline-flex items-center gap-1 rounded-full px-2.5 py-1 font-medium transition-colors",
            activeTopicId === null
              ? "bg-primary/15 text-foreground"
              : "bg-secondary/60 text-muted-foreground hover:bg-secondary hover:text-foreground",
          )}
        >
          <span>{t("agent_chat.topics_all")}</span>
        </button>

        {topics.map((topic) => {
          const selected = activeTopicId === topic.topic_id;
          if (editingId === topic.topic_id) {
            return (
              <form
                key={topic.topic_id}
                onSubmit={(e) => void handleRename(e, topic.topic_id)}
                className="inline-flex items-center gap-1 rounded-full bg-secondary px-2 py-0.5"
              >
                <input
                  type="text"
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                  data-testid={`topic-rename-input-${topic.topic_id}`}
                  aria-label={t("agent_chat.topics_rename")}
                  maxLength={120}
                  autoFocus
                  className="w-28 bg-transparent text-xs text-foreground outline-none"
                />
                <button
                  type="submit"
                  disabled={busy || !editName.trim()}
                  aria-label={t("agent_chat.topics_create")}
                  className="text-foreground hover:text-primary disabled:opacity-50"
                >
                  <Check className="h-3 w-3" />
                </button>
                <button
                  type="button"
                  onClick={() => setEditingId(null)}
                  aria-label={t("agent_chat.topics_cancel")}
                  className="text-muted-foreground hover:text-foreground"
                >
                  <X className="h-3 w-3" />
                </button>
              </form>
            );
          }

          const modelHint = topic.model
            ? `${t("agent_chat.topics_model_badge")}: ${topic.model}`
            : undefined;

          return (
            <div
              key={topic.topic_id}
              className={cn(
                "inline-flex items-center gap-1 rounded-full px-2.5 py-1 font-medium transition-colors",
                selected
                  ? "bg-primary/15 text-foreground"
                  : "bg-secondary/60 text-muted-foreground hover:bg-secondary hover:text-foreground",
              )}
            >
              <button
                type="button"
                role="tab"
                aria-selected={selected}
                title={modelHint ?? topic.name}
                data-testid={`topic-chip-${topic.topic_id}`}
                onClick={() => handleSelect(topic)}
                className="inline-flex items-center gap-1"
              >
                <Tag className="h-3 w-3 shrink-0 opacity-70" aria-hidden />
                <span className="max-w-[10rem] truncate">{topic.name}</span>
                {topic.turn_count > 0 && (
                  <span className="tabular-nums opacity-70">{topic.turn_count}</span>
                )}
              </button>
              {selected && (
                <>
                  <button
                    type="button"
                    data-testid={`topic-rename-btn-${topic.topic_id}`}
                    title={t("agent_chat.topics_rename")}
                    aria-label={t("agent_chat.topics_rename")}
                    onClick={() => {
                      setEditingId(topic.topic_id);
                      setEditName(topic.name);
                    }}
                    className="ml-0.5 rounded p-0.5 text-muted-foreground hover:text-foreground"
                  >
                    <Pencil className="h-2.5 w-2.5" />
                  </button>
                  <button
                    type="button"
                    data-testid={`topic-delete-btn-${topic.topic_id}`}
                    title={t("agent_chat.topics_delete")}
                    aria-label={t("agent_chat.topics_delete")}
                    onClick={() => void deleteTopic(sessionId, topic.topic_id)}
                    className="rounded p-0.5 text-muted-foreground hover:text-destructive"
                  >
                    <Trash2 className="h-2.5 w-2.5" />
                  </button>
                </>
              )}
            </div>
          );
        })}

        {adding ? (
          <form
            onSubmit={(e) => void handleCreate(e)}
            className="inline-flex items-center gap-1 rounded-full bg-secondary px-2 py-0.5"
          >
            <input
              type="text"
              value={draftName}
              onChange={(e) => setDraftName(e.target.value)}
              placeholder={t("agent_chat.topics_new_placeholder")}
              data-testid="topic-create-input"
              maxLength={120}
              autoFocus
              className="w-32 bg-transparent text-xs text-foreground placeholder:text-muted-foreground outline-none"
            />
            <button
              type="submit"
              disabled={busy || !draftName.trim()}
              data-testid="topic-create-submit"
              aria-label={t("agent_chat.topics_create")}
              className="text-foreground hover:text-primary disabled:opacity-50"
            >
              <Check className="h-3 w-3" />
            </button>
            <button
              type="button"
              onClick={() => {
                setAdding(false);
                setDraftName("");
              }}
              aria-label={t("agent_chat.topics_cancel")}
              className="text-muted-foreground hover:text-foreground"
            >
              <X className="h-3 w-3" />
            </button>
          </form>
        ) : (
          <button
            type="button"
            data-testid="topic-add-button"
            title={t("agent_chat.topics_new")}
            aria-label={t("agent_chat.topics_new")}
            onClick={() => setAdding(true)}
            className="inline-flex items-center gap-1 rounded-full px-2 py-1 text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
          >
            <Plus className="h-3 w-3" />
            <span>{t("agent_chat.topics_new")}</span>
          </button>
        )}
      </div>

      <button
        type="button"
        aria-pressed={finalAnswersOnly}
        data-testid="final-answers-only-toggle"
        title={t("agent_chat.topics_final_only_hint")}
        onClick={toggleFinalAnswersOnly}
        className={cn(
          "inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-1 font-medium transition-colors",
          finalAnswersOnly
            ? "bg-primary/15 text-foreground"
            : "text-muted-foreground hover:bg-secondary hover:text-foreground",
        )}
      >
        <MessageSquareText className="h-3.5 w-3.5" aria-hidden />
        <span>{t("agent_chat.topics_final_only")}</span>
      </button>
    </div>
  );
}

/**
 * Compact selector rendered beneath a completed turn so the user can assign
 * or reclassify it to another topic without re-running the LLM.
 */
export function TurnTopicPicker({
  turnId,
  topics,
  assignedTopicId,
  onAssign,
}: {
  turnId: string;
  topics: ChatTopic[];
  assignedTopicId: string | undefined;
  onAssign: (turnId: string, topicId: string | null) => void;
}) {
  const t = useT();
  if (topics.length === 0) return null;
  return (
    <div className="mt-1 flex items-center gap-1.5 text-[11px] text-muted-foreground">
      <Tag className="h-3 w-3 shrink-0 opacity-60" aria-hidden />
      <select
        data-testid={`turn-topic-select-${turnId}`}
        aria-label={t("agent_chat.topics_reclassify_label")}
        value={assignedTopicId ?? ""}
        onChange={(event) => onAssign(turnId, event.target.value || null)}
        className="rounded bg-transparent px-1 py-0.5 text-[11px] text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus:outline-none focus:ring-1 focus:ring-ring"
      >
        <option value="">{t("agent_chat.topics_unassigned")}</option>
        {topics.map((topic) => (
          <option key={topic.topic_id} value={topic.topic_id}>
            {topic.name}
          </option>
        ))}
      </select>
    </div>
  );
}
