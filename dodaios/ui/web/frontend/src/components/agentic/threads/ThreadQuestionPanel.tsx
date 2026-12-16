import { useQuestionPreview } from "./useQuestionPreview";
import { useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, MessageCircleQuestion } from "lucide-react";
import type { QuestionState, Timeline, ToolBlock } from "@/components/agentchat/reduce";
import { fill, useT } from "@/i18n";
import type { QuestionSubmitAnswer } from "@/lib/agentChatApi";
import { cn } from "@/lib/utils";
import { useThreadChat } from "./threadModel";

/**
 * The newest open question card of the newest turn, if any. A turn carried on
 * across an app restart asks again on a new card, and only the newest one is
 * still waited on.
 */
function openQuestion(timeline: Timeline): { block: ToolBlock; question: QuestionState } | null {
  for (let i = timeline.items.length - 1; i >= 0; i--) {
    const item = timeline.items[i];
    if (item.type !== "turn") continue;
    for (let j = item.blocks.length - 1; j >= 0; j--) {
      const block = item.blocks[j];
      if (block.kind === "tool" && block.question && !block.question.closed) return { block, question: block.question };
    }
    return null;
  }
  return null;
}

type QuestionPanelDraft = { optionIndex: number } | { text: string };

/** At most one "still answering" ping per 20 seconds while stepping through a multi-question card. */
const QUESTION_TOUCH_EVERY_MS = 20_000;

export function QuestionPanel({ timeline }: { timeline: Timeline }) {
  const t = useT();
  const chat = useThreadChat();
  const open = openQuestion(useQuestionPreview() ?? timeline);
  const questionId = open?.question.questionId ?? null;
  const [drafts, setDrafts] = useState<Record<number, QuestionPanelDraft>>({});
  const [cursor, setCursor] = useState<number | null>(null);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const lastTouch = useRef(0);

  useEffect(() => {
    setDrafts({});
    setCursor(null);
    setText("");
    setError("");
    lastTouch.current = 0;
  }, [questionId]);

  if (!open) return null;
  const { question } = open;
  const firstOpen = question.answers.findIndex((answer) => answer === null);
  if (firstOpen < 0) return null;
  const index = cursor !== null && cursor >= 0 && cursor < question.questions.length && question.answers[cursor] === null
    ? cursor
    : firstOpen;
  const item = question.questions[index];
  const currentDraft = drafts[index];
  const selectedOption = currentDraft && "optionIndex" in currentDraft ? currentDraft.optionIndex : null;

  let prevIndex = -1;
  for (let i = index - 1; i >= 0; i--) {
    if (question.answers[i] === null) {
      prevIndex = i;
      break;
    }
  }
  let nextIndex = -1;
  for (let i = index + 1; i < question.questions.length; i++) {
    if (question.answers[i] === null) {
      nextIndex = i;
      break;
    }
  }
  const canGoNext = nextIndex >= 0 && currentDraft !== undefined;

  const goTo = (target: number) => {
    const targetDraft = drafts[target];
    setCursor(target);
    setText(targetDraft && "text" in targetDraft ? targetDraft.text : "");
    setError("");
  };

  const touchLiveCard = () => {
    if (question.deferred || question.closed) return;
    const now = Date.now();
    if (now - lastTouch.current < QUESTION_TOUCH_EVERY_MS) return;
    lastTouch.current = now;
    void chat.getState().touchQuestion?.(question.questionId);
  };

  const answer = async (payload: QuestionPanelDraft) => {
    setError("");
    if (question.questions.length === 1) {
      setSending(true);
      try {
        await chat.getState().answerQuestion(question.questionId, index, payload);
        setText("");
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      } finally {
        setSending(false);
      }
      return;
    }

    const nextDrafts: Record<number, QuestionPanelDraft> = { ...drafts, [index]: payload };
    let nextUnanswered = -1;
    for (let i = index + 1; i < question.questions.length; i++) {
      if (question.answers[i] === null && !nextDrafts[i]) {
        nextUnanswered = i;
        break;
      }
    }
    if (nextUnanswered < 0) {
      for (let i = 0; i < question.questions.length; i++) {
        if (question.answers[i] === null && !nextDrafts[i]) {
          nextUnanswered = i;
          break;
        }
      }
    }

    setDrafts(nextDrafts);
    if (nextUnanswered >= 0) {
      setCursor(nextUnanswered);
      setText("");
      touchLiveCard();
      return;
    }

    setSending(true);
    try {
      const state = chat.getState();
      if (state.submitQuestion) {
        const answers: QuestionSubmitAnswer[] = question.questions.map((_, i) => {
          if (question.answers[i] !== null) return { skip: true };
          const picked = nextDrafts[i];
          if (!picked) return { skip: true };
          return "optionIndex" in picked ? { option_index: picked.optionIndex } : { text: picked.text };
        });
        await state.submitQuestion(question.questionId, answers);
      } else {
        for (let i = 0; i < question.questions.length; i++) {
          if (question.answers[i] !== null) continue;
          const picked = nextDrafts[i];
          if (picked) await state.answerQuestion(question.questionId, i, picked);
        }
      }
      setText("");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSending(false);
    }
  };
  return <div data-testid="thread-question" className="border-b border-border px-4 py-3">
    <div className="flex items-start gap-2.5">
      <MessageCircleQuestion aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-accent" />
      <div className="min-w-0 flex-1">
        <div className="flex items-center justify-between gap-2">
          <p className="text-xs text-muted-foreground">{fill(t("ide_threads.asks"), { asker: question.asker || t("ide_threads.the_agent") })}{question.questions.length > 1 ? ` · ${fill(t("ide_threads.n_of"), { index: index + 1, count: question.questions.length })}` : ""}</p>
          {(prevIndex >= 0 || canGoNext) && <div className="flex items-center gap-1">
            {prevIndex >= 0 && <button type="button" data-testid="thread-question-back" disabled={sending}
              onClick={() => goTo(prevIndex)}
              className="inline-flex items-center gap-0.5 rounded-md px-2 py-0.5 text-xs text-muted-foreground hover:bg-secondary hover:text-foreground disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
              <ChevronLeft aria-hidden className="h-3.5 w-3.5" />{t("question_card.back")}
            </button>}
            {canGoNext && <button type="button" data-testid="thread-question-next" disabled={sending}
              onClick={() => goTo(nextIndex)}
              className="inline-flex items-center gap-0.5 rounded-md px-2 py-0.5 text-xs text-muted-foreground hover:bg-secondary hover:text-foreground disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
              {t("question_card.next")}<ChevronRight aria-hidden className="h-3.5 w-3.5" />
            </button>}
          </div>}
        </div>
        <p className="mt-0.5 text-sm font-medium text-foreground-strong">{item.question}</p>
        <div className="mt-2 flex flex-col gap-1">
          {item.options.map((option, optionIndex) => <button key={optionIndex} type="button" disabled={sending}
            data-selected={selectedOption === optionIndex ? "true" : undefined}
            aria-pressed={selectedOption === optionIndex ? true : undefined}
            onClick={() => void answer({ optionIndex })}
            className={cn(
              "flex w-full items-start gap-2 rounded-lg border px-3 py-2 text-left text-sm hover:bg-secondary disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              selectedOption === optionIndex ? "border-accent bg-accent/10" : "border-border",
            )}>
            <span className="min-w-0 flex-1"><span className="text-foreground">{option.label}</span>
              {option.description && <span className="block text-xs text-muted-foreground">{option.description}</span>}</span>
            {optionIndex < item.recommendedCount && <span className="shrink-0 text-xs text-accent">{t("ide_git.recommended")}</span>}
          </button>)}
        </div>
        <form className="mt-2 flex gap-2" onSubmit={(event) => { event.preventDefault(); if (text.trim()) void answer({ text: text.trim() }); }}>
          <input value={text} onChange={(event) => setText(event.target.value)} placeholder={t("ide_threads.own_answer")} disabled={sending}
            className="min-w-0 flex-1 rounded-lg border border-input bg-background px-3 py-1.5 text-sm text-foreground outline-none focus:ring-2 focus:ring-ring" />
          <button type="button" disabled={sending} onClick={() => void chat.getState().skipQuestion(question.questionId).catch((err: unknown) => setError(err instanceof Error ? err.message : String(err)))}
            className="rounded-lg px-3 py-1.5 text-sm text-muted-foreground hover:bg-secondary">{t("ide_threads.skip")}</button>
        </form>
        {error && <p role="alert" className="mt-1 text-xs text-destructive">{error}</p>}
      </div>
    </div>
  </div>;
}
