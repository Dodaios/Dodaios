import { useQuestionPreview } from "./useQuestionPreview";
import { useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Check, MessageCircleQuestion, Pencil, X } from "lucide-react";
import type { QuestionState, Timeline, ToolBlock } from "@/components/agentchat/reduce";
import { fill, useT } from "@/i18n";
import { DictationButton } from "@/components/agentchat/DictationButton";
import { useComposerDictation } from "@/components/agentchat/useComposerDictation";
import { patchQuestionDraft, useQuestionDraft } from "@/components/agentchat/questions/questionDraftStore";
import {
  EMPTY_ANSWER, hasAnswer, pickSingle, seriesPayload, toggleMulti, withText, type LocalAnswer,
} from "@/components/agentchat/questions/questionModel";
import { BrandedSelect } from "@/components/ui/select";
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

/**
 * The active coding-agent question card currently displayed above the composer,
 * or null when no unanswered question is open. Shared by `QuestionPanel` and
 * `ThreadComposer` so the sub-agent tray hides for the exact lifetime of the panel.
 */
export function useOpenQuestion(
  timeline: Timeline,
): { sessionId: string; block: ToolBlock; question: QuestionState } | null {
  const chat = useThreadChat();
  const sessionId = chat((state) => state.activeSessionId);
  const open = openQuestion(useQuestionPreview() ?? timeline);
  if (!open || !sessionId || !open.question.answers.includes(null)) return null;
  return { sessionId, ...open };
}

export function QuestionPanel({ timeline }: { timeline: Timeline }) {
  const open = useOpenQuestion(timeline);
  if (!open) return null;
  const id = JSON.stringify(["thread", open.sessionId, open.question.questionId]);
  return <QuestionSeries key={id} id={id} question={open.question} />;
}

const iconButton = "inline-flex size-7 items-center justify-center rounded-full hover:bg-secondary hover:text-foreground disabled:opacity-30 disabled:pointer-events-none";
const action = "rounded-full px-3 py-1.5 text-xs font-medium disabled:opacity-40";

function QuestionSeries({ id, question }: { id: string; question: QuestionState }) {
  const t = useT();
  const chat = useThreadChat();
  const { questions, answers, questionId } = question;
  const { step, answers: drafts } = useQuestionDraft(id);
  const pending = questions.map((_, i) => i).filter((i) => answers[i] === null);
  const index = pending.includes(step) ? step : pending[0];
  const item = questions[index];
  const local = drafts[index] ?? EMPTY_ANSWER;
  const [collapsed, setCollapsed] = useState(false);
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const lastTouch = useRef(0);
  const input = useRef<HTMLTextAreaElement>(null);
  const beforeMic = useRef<LocalAnswer | null>(null);
  const position = pending.indexOf(index);
  const next = pending[position + 1];
  const missing = pending.find((i) => i !== index && !hasAnswer(drafts[i]));
  const destination = next ?? missing;
  const label = fill(t("question_card.step"), { current: index + 1, total: questions.length });

  function touch() {
    if (question.deferred || Date.now() - lastTouch.current < 20_000) return;
    lastTouch.current = Date.now();
    void chat.getState().touchQuestion?.(questionId);
  }

  function go(target: number) {
    setError("");
    patchQuestionDraft(id, (draft) => ({ ...draft, step: target }));
    touch();
  }

  function update(change: (answer: LocalAnswer) => LocalAnswer) {
    setError("");
    patchQuestionDraft(id, (draft) => {
      const updated = draft.answers.slice();
      updated[index] = change(updated[index] ?? EMPTY_ANSWER);
      return { ...draft, answers: updated };
    });
    touch();
  }

  // The main composer remains mounted. Only this microphone may write into the card.
  const mic = useComposerDictation((value) => {
    update((current) => {
      const text = typeof value === "function" ? value(current.text) : value;
      const original = beforeMic.current;
      return original && text === original.text ? original : withText(current, item, text);
    });
  }, undefined, { ref: input, value: local.text }, true);
  const locked = sending || mic.awaitingText;

  async function advance() {
    if (locked || !hasAnswer(local)) return;
    if (destination !== undefined) return go(destination);
    setError("");
    // A successful submission stays locked until the matching resolution event.
    setSending(true);
    const state = chat.getState();
    try {
      if (questions.length > 1 && state.submitQuestion) {
        const payload = seriesPayload(question, drafts);
        await state.submitQuestion(questionId, payload.map((answer, i) => answers[i] ? { skip: true } : answer));
      } else {
        for (const i of pending) {
          const answer = drafts[i];
          if (answer.skipped) await state.skipQuestion(questionId, i);
          else if (questions[i].kind === "multi") {
            await state.answerQuestion(questionId, i, { optionIndices: answer.picks, text: answer.text.trim() });
          } else {
            await state.answerQuestion(questionId, i, answer.picks.length
              ? { optionIndex: answer.picks[0] } : { text: answer.text.trim() });
          }
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : t("question_card.failed"));
      setSending(false);
    }
  }

  if (collapsed) return <button type="button" onClick={() => setCollapsed(false)}
    className="mb-2 flex w-full items-center gap-2 rounded-2xl border border-border bg-card px-4 py-2 text-sm">
    <MessageCircleQuestion className="size-4 shrink-0" />
    <span className="truncate">{item.question}</span><span className="ml-auto shrink-0 text-muted-foreground">{label}</span>
  </button>;

  return <section data-testid="thread-question" aria-label={t("question_card.aria")}
    onKeyDown={(event) => {
      if (event.key === "Escape" && mic.awaitingText) { event.stopPropagation(); mic.cancel(); }
    }}
    className="mb-2 flex max-h-[50dvh] flex-col overflow-hidden rounded-[20px] border border-border-strong/75 bg-card text-sm shadow-lg">
    <header className="flex items-center gap-1 px-3 pt-2 text-xs text-muted-foreground">
      <MessageCircleQuestion aria-hidden className="mx-1 size-4" />
      <span className="mr-auto truncate">{question.asker || t("agent_attention.kind_question")}</span>
      {questions.length > 1 && <>
        <button type="button" className={iconButton} aria-label={t("question_card.back")}
          data-testid={position > 0 ? "thread-question-back" : undefined} disabled={locked || position === 0}
          onClick={() => go(pending[position - 1])}><ChevronLeft className="size-4" /></button>
        <BrandedSelect ariaLabel={t("question_card.menu")} disabled={locked} value={String(index)}
          className="w-auto gap-1 bg-transparent px-1.5 py-1 text-xs tabular-nums text-muted-foreground"
          onValueChange={(value) => go(Number(value))}
          options={questions.map((q, i) => ({
            value: String(i), label: `${i + 1}. ${q.question}`, triggerLabel: label, disabled: answers[i] !== null,
          }))} />
        <button type="button" className={iconButton} aria-label={t("question_card.next")}
          data-testid="thread-question-next" disabled={locked || next === undefined}
          onClick={() => go(next)}><ChevronRight className="size-4" /></button>
      </>}
      <button type="button" aria-label={t("common.close")} className={iconButton} disabled={locked}
        onClick={() => setCollapsed(true)}><X className="size-3.5" /></button>
    </header>
    <div key={index} className="min-h-0 overflow-y-auto overscroll-contain px-2 pb-1">
      <p aria-live="polite" className="break-words px-2 py-2 font-semibold leading-5 text-foreground-strong">{item.question}</p>
      {item.kind === "multi" && <p className="px-2 pb-1 text-xs text-muted-foreground">{t("question_card.pick_many")}</p>}
      {item.options.map((option, i) => {
        const picked = local.picks.includes(i);
        return <button type="button" key={i} disabled={locked} data-selected={picked} aria-pressed={picked}
          onClick={() => {
            if (item.kind === "multi") update((answer) => toggleMulti(answer, i));
            else {
              update(() => pickSingle(i));
              if (next !== undefined) go(next);
            }
          }}
          className={cn("flex w-full items-start gap-2.5 rounded-xl px-2 py-2 text-left transition-colors hover:bg-secondary focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring",
            picked && "bg-accent/10 text-accent")}>
          <span aria-hidden className={cn("grid size-5 shrink-0 place-items-center rounded-md border border-border-strong bg-secondary text-xs tabular-nums text-muted-foreground",
            picked && "border-accent bg-accent text-accent-foreground")}>{picked ? <Check className="size-3.5" /> : i + 1}</span>
          <span className="min-w-0 flex-1 break-words leading-5">
            <span className="font-medium">{option.label}</span>
            {i < item.recommendedCount && <span className="ml-2 text-xs text-accent">{t("question_card.recommended")}</span>}
            {option.description && <span className="block text-xs leading-5 text-muted-foreground">{option.description}</span>}
          </span>
        </button>;
      })}
      {item.recommendationReason && <details className="px-2 py-1 text-xs text-muted-foreground">
        <summary className="cursor-pointer">{t("question_card.why_toggle")}</summary>{item.recommendationReason}
      </details>}
    </div>
    <form className="flex flex-wrap items-center gap-1 px-3 pb-3 pt-1" onSubmit={(event) => { event.preventDefault(); void advance(); }}>
      {item.allowCustom && <div className="flex min-w-[9rem] flex-1 items-center gap-2 rounded-xl px-1 focus-within:bg-secondary/50">
        <Pencil aria-hidden className="size-3.5 shrink-0 text-muted-foreground" />
        <textarea ref={input} rows={1} placeholder={t("ide_threads.own_answer")} aria-label={t("question_card.own_answer")}
          value={local.text} disabled={sending} readOnly={mic.awaitingText}
          className="max-h-24 min-w-0 flex-1 resize-none bg-transparent py-2 leading-5 outline-none [field-sizing:content]"
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              void advance();
            }
          }}
          onChange={(event) => { const text = event.target.value; update((answer) => withText(answer, item, text)); }} />
        <DictationButton shape="round" dictating={mic.dictating} transcribing={mic.finishing}
          disabled={sending || mic.micHeld} startLabel={t("chats_view.dictation_start")} stopLabel={t("chats_view.dictation_stop")}
          onCancel={mic.cancel} onToggle={() => {
            if (!mic.dictating) { beforeMic.current = local; input.current?.focus(); }
            mic.toggle();
          }} />
      </div>}
      {!mic.awaitingText && <div className="ml-auto flex items-center gap-2">
        <button type="button" disabled={locked} aria-pressed={local.skipped}
          className={cn(action, "border border-border-strong hover:bg-secondary", local.skipped && "text-accent")}
          onClick={() => {
            update(() => ({ ...EMPTY_ANSWER, skipped: true }));
            if (next !== undefined) go(next);
          }}>{t(local.skipped ? "question_card.skipped_chip" : "question_card.skip")}</button>
        <button type="submit" disabled={locked || !hasAnswer(local)} data-testid="thread-question-continue"
          className={cn(action, "bg-foreground text-background hover:opacity-90")}>
          {t(sending ? "question_card.sending" : destination !== undefined ? "question_card.next" : "question_card.send")}
        </button>
      </div>}
    </form>
    {error && <p role="alert" className="px-4 pb-3 text-xs text-destructive">{error}</p>}
  </section>;
}
