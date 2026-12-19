/** A passive view of a single, already-authorized coding turn. */
import { memo, useContext, type ReactNode } from "react";
import {
  ArrowRightLeft,
  Box,
  ChevronDown,
  FilePlus2,
  FileText,
  FlaskConical,
  Folder,
  Image,
  Pencil,
  Search,
  SquareTerminal,
  Wrench,
  X,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { useT } from "@/i18n";
import { AgentMark } from "@/components/agentic/AgentMark";
import { DictationButton } from "@/components/agentchat/DictationButton";
import { DiffView } from "@/components/agentic/threads/ThreadDiff";
import { composerPlaceholder } from "@/components/agentic/threads/composerPlaceholder";
import {
  BUTTON,
  COMPOSER_CONTROL_CLASS,
  DeskCard,
  DeskHeader,
  DeskOverview,
  Heading,
  ROW,
  Separator,
  StepRow,
  Target,
  TRIGGER,
  WorkRow,
  providerFor,
} from "canopy:thread-parts";
import { PetMark, Surface } from "../adapter";
import { useDesk } from "../i18n";
import type { DeskAction, DeskData, DeskEdit } from "../contract";

const marks: Record<string, ReactNode> = {
  writing: <Pencil />,
  testing: <SquareTerminal />,
  building: <SquareTerminal />,
  shell: <SquareTerminal />,
  reading: <FileText />,
  searching: <Search />,
  delegating: <ArrowRightLeft />,
};

function passive() {
  // A display has no input bridge, clipboard or command handlers.
}

function Microphone() {
  const t = useT();
  return (
    <DictationButton
      shape="round"
      dictating={false}
      onToggle={passive}
      startLabel={t("chats_view.dictation_start")}
      stopLabel={t("chats_view.dictation_stop")}
    />
  );
}

// The closed controls use exactly the host's fallback triggers. A selected
// model, effort level or permission mode is private to the real application.
function Picker({
  model,
  title,
  id,
  children,
}: {
  model?: boolean;
  title: string;
  id: string;
  children: ReactNode;
}) {
  return (
    <>
      {!model && <Separator />}
      <button
        type="button"
        role="combobox"
        aria-expanded={false}
        aria-readonly
        data-testid={id}
        aria-label={title}
        tabIndex={-1}
        className={cn(
          "flex w-full items-center gap-2 rounded-md bg-input px-3 py-2 text-left text-sm text-foreground",
          model ? COMPOSER_CONTROL_CLASS : TRIGGER,
        )}
      >
        {children}
        <ChevronDown
          aria-hidden
          className="h-4 w-4 shrink-0 text-muted-foreground transition-transform"
        />
      </button>
    </>
  );
}

// A replay changes the editor step on each frame. Keep the actual composer
// controls mounted throughout that animation.
function Model() {
  const t = useT();
  const data = useDesk();
  const provider = providerFor(data.runner);
  return (
    <span className="inline-flex min-w-0 items-center">
      <Picker model title={t("ide_threads.agent_model_aria")} id="thread-model-picker">
        {provider && (
          <AgentMark agent={provider.agent} label={provider.label} variant="plain" size="sm" />
        )}
        <span className="min-w-0 flex-1 truncate">
          {provider?.label || data.label || t("ide_threads.choose_agent")}
        </span>
      </Picker>
    </span>
  );
}

function Effort() {
  const t = useT();
  return (
    <Picker title={t("agent_chat.pick_effort")} id="thread-effort-picker">
      <span className="min-w-0 flex-1 truncate">{t("agent_chat.pick_effort")}</span>
    </Picker>
  );
}

function Access() {
  const t = useT();
  return (
    <Picker title={t("ide_threads.access_aria")} id="thread-access-picker">
      <span className="min-w-0 flex-1 truncate">{t("agent_chat.pick_permission")}</span>
    </Picker>
  );
}

function Composer() {
  const t = useT();
  const data = useDesk();
  const placeholder = data.running ? t("ide_threads.queue_placeholder") : composerPlaceholder([], t);
  return (
    <div className="selection-text-only pointer-events-none relative shrink-0 bg-gradient-to-t from-background from-[length:calc(100%-1.5rem)] to-transparent px-5 pb-4 pt-6">
      <div className="selection-text-only mx-auto w-full max-w-[760px]">
        <div className="relative rounded-[20px]">
          <DeskCard
            working={data.running}
            placeholder={placeholder}
            AgentModelPicker={Model}
            EffortPicker={Effort}
            AccessPicker={Access}
            DictationButton={Microphone}
          />
        </div>
        {data.project && (
          <div
            className="relative mx-auto -mt-4 flex w-[calc(100%-2.75rem)] select-none items-center gap-2 rounded-b-2xl border border-t-0 border-border bg-sidebar pb-1 pe-2 ps-1 pt-5"
            data-testid="thread-branch-bar"
          >
            <div className="flex min-w-0 flex-1 items-center gap-0.5">
              <span className={BUTTON} data-testid="thread-folder">
                <Folder aria-hidden className="h-3.5 w-3.5 shrink-0" />
                <span className="max-w-[240px] truncate">{data.project}</span>
              </span>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

function Step({ action, words }: { action: DeskAction; words: DeskData["words"] }) {
  return (
    <StepRow
      icon={marks[action.phase] ?? <Wrench />}
      words={words["op_" + action.phase] || words.op_working}
      trailing={
        <>
          {action.result === "error" && (
            <X aria-hidden className="h-3 w-3 shrink-0 text-destructive/70" />
          )}
          {action.result === "cancelled" && (
            <span className="text-muted-foreground/70">{words.cancelled}</span>
          )}
        </>
      }
    />
  );
}

function EditEvidence({ edit, words }: { edit: DeskEdit; words: DeskData["words"] }) {
  const label = edit.snapshot
    ? words.saved_view
    : edit.operation === "create"
      ? words.created
      : words.edited;
  const lines = edit.diff
    ? edit.lines.map((value) => ({
        kind: value[0] === "+" ? ("add" as const) : ("del" as const),
        text: value.slice(1),
      }))
    : [];
  // The typed replay lives on the editor surface. Show the related work on
  // the thread only after that replay, and never reconstruct unseen lines.
  const showDiff = edit.diff && edit.step >= 28 && lines.length > 0;
  const start = edit.start < edit.end ? Math.max(0, edit.start - 2) : 0;
  const showCode = !edit.diff && edit.step >= 28 && edit.lines.length > 0;
  return (
    <StepRow
      icon={edit.operation === "create" ? <FilePlus2 /> : <Pencil />}
      words={
        <>
          {label} <Target text={edit.name} file />
        </>
      }
      startOpen
      testId="thread-screen-edit"
    >
      {showDiff ? (
        <div className="[&_pre]:!max-h-[88px]">
          <DiffView
            files={[
              {
                path: edit.name,
                added: lines.filter((line) => line.kind === "add").length,
                removed: lines.filter((line) => line.kind === "del").length,
                lines,
                created: edit.operation === "create",
                truncated: 0,
              },
            ]}
          />
        </div>
      ) : showCode ? (
        <pre className="m-0 max-h-28 overflow-hidden rounded-lg border border-border px-3 py-2 font-mono text-xs leading-5 text-foreground-secondary">
          {edit.lines.slice(start, start + 4).join("\n")}
        </pre>
      ) : null}
    </StepRow>
  );
}

function Timeline({ data }: { data: DeskData }) {
  const t = useT();
  const { words, edit } = data;
  const recent = data.recent.slice(0, 4).reverse();
  const shell = data.shell && data.shell !== "Shell" ? data.shell : "";
  const liveCommand = data.running && data.shellState === "running";
  const confirmed = data.shellState === "done" || data.shellState === "error";
  const activity = words[data.running ? data.activity : data.state] || words.working;
  return (
    <div className="relative min-h-0 flex-1">
      <div
        data-testid="thread-timeline"
        className="selection-text-only relative flex h-full flex-col-reverse overflow-hidden scrollbar-jarvis"
      >
        <div className="mx-auto flex min-h-full w-full max-w-3xl shrink-0 flex-col gap-5 px-5 pt-6">
          <div
            className="flex min-w-0 flex-col gap-5"
            data-testid="thread-turn"
            data-status={data.state}
          >
            {recent.length > 0 && (
              <WorkRow label={t("work_trace.activity_tools")} expanded onToggle={passive}>
                <div
                  role="region"
                  aria-label={t("thread_turn.steps")}
                  data-testid="thread-steps"
                  className="mb-1 mt-3 max-h-[22rem] overflow-y-auto overscroll-contain pr-1 scrollbar-jarvis"
                >
                  {recent.map((action, index) => (
                    <Step action={action} words={words} key={index} />
                  ))}
                </div>
              </WorkRow>
            )}
            {edit && <EditEvidence edit={edit} words={words} />}
            {shell && (
              <StepRow
                icon={<SquareTerminal />}
                words={
                  <>
                    {confirmed ? t("thread_turn.ran") : words.op_shell} <Target text={shell} />
                  </>
                }
                live={liveCommand}
                testId="thread-screen-command"
                startOpen
                trailing={
                  data.shellState === "error" && <X className="h-3 w-3 shrink-0 text-destructive/70" />
                }
              >
                {!edit && (
                  <pre className="m-0 max-h-24 overflow-y-auto whitespace-pre-wrap rounded-lg bg-secondary px-3 py-2 font-mono text-xs leading-5 text-foreground [overflow-wrap:anywhere] scrollbar-jarvis">
                    $ {shell}
                  </pre>
                )}
              </StepRow>
            )}
            <div
              className="-mt-1 flex h-7 min-w-0 items-center gap-2.5 text-sm text-muted-foreground"
              data-testid={data.running ? "thread-working" : "thread-turn-closing"}
            >
              {data.running && <PetMark size={24} />}
              <span
                className={cn(
                  "truncate",
                  data.running && "live-tool-shine",
                  data.state === "error" && "text-destructive",
                )}
              >
                {activity}
              </span>
              {data.partner && (
                <span className="truncate text-xs text-muted-foreground/80">· {data.partner}</span>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

function Overview({ data }: { data: DeskData }) {
  const { words, product } = data;
  const mark = providerFor(data.runner);
  const t = useT();
  const counts = new Intl.NumberFormat(data.lang);
  // The host card is 288 px wide with a 12 px right inset. A 312 px
  // centered positioning block leaves equal margins on the side display.
  return (
    <div className="relative mx-auto h-full w-[312px]">
      <DeskOverview folder={data.project}>
        <Heading label={words.agent} />
        <div className={ROW}>
          {mark ? (
            <AgentMark agent={mark.agent} label={mark.label} size="sm" variant="plain" />
          ) : (
            <PetMark size={20} />
          )}
          <span className="truncate">{mark?.label || data.label || words.agent}</span>
          <span
            className={cn(
              "ml-auto truncate text-xs text-muted-foreground",
              data.running && "live-tool-shine",
            )}
          >
            {words[data.running ? data.activity : data.state] || words.working}
          </span>
        </div>
        {data.partner && (
          <div className={ROW}>
            <ArrowRightLeft className="h-4 w-4 shrink-0 text-muted-foreground" />
            <span className="truncate">{data.partner}</span>
          </div>
        )}
        {data.recent.length > 0 && (
          <section>
            <Heading label={words.recent_activity} />
            {data.recent.map((action, i) => (
              <div className={ROW} key={i}>
                <span className="flex h-4 w-4 shrink-0 items-center justify-center text-muted-foreground [&_svg]:h-3.5 [&_svg]:w-3.5">
                  {marks[action.phase] || <Wrench />}
                </span>
                <span className="truncate">{words["op_" + action.phase] || words.op_working}</span>
                {action.result === "error" && <X className="h-3 w-3 shrink-0 text-destructive/70" />}
                <span className="ml-auto shrink-0 text-xs tabular-nums text-muted-foreground">
                  {action.stamp}
                </span>
              </div>
            ))}
          </section>
        )}
        {data.files > 0 && (
          <Heading label={t("ide_threads.overview.edited_files")} count={counts.format(data.files)} />
        )}
        {(data.passed > 0 || data.failed > 0) && (
          <div className={ROW}>
            <FlaskConical className="h-4 w-4 shrink-0 text-muted-foreground" />
            <span className="truncate">{words.checks}</span>
            <span className="ml-auto flex shrink-0 items-center gap-2 pl-2 text-xs tabular-nums">
              {data.passed > 0 && (
                <span className="text-success">
                  {words.done} {counts.format(data.passed)}
                </span>
              )}
              {data.failed > 0 && (
                <span className="text-destructive">
                  {words.error} {counts.format(data.failed)}
                </span>
              )}
            </span>
          </div>
        )}
        {product && (
          <section>
            <Heading label={product.paper ? words.artwork : words.viewport} />
            <div className={ROW}>
              {product.paper ? (
                <Image className="h-4 w-4 shrink-0 text-muted-foreground" />
              ) : (
                <Box className="h-4 w-4 shrink-0 text-muted-foreground" />
              )}
              <span className="shrink-0">{product.format}</span>
              <span className="ml-auto truncate text-xs tabular-nums text-muted-foreground">
                {product.paper
                  ? product.width + " × " + product.height + " px"
                  : counts.format(product.triangles) + " " + words.triangles}
              </span>
            </div>
          </section>
        )}
      </DeskOverview>
    </div>
  );
}

export const Thread = memo(function Thread({ data }: { data: DeskData }) {
  const side = useContext(Surface) === "thread";
  if (side && !data.edit) return <Overview data={data} />;
  const mark = providerFor(data.runner);
  const title = data.project || mark?.label || data.label || data.words.agent;
  return (
    <div className="relative flex h-full min-h-0 flex-col" data-testid="thread-view">
      <DeskHeader
        title={title}
        mark={mark}
        code={data.badge}
        folder={data.project}
        busy={data.running || data.state === "waiting"}
        navCollapsed={side}
      />
      <Timeline data={data} />
      <Composer />
    </div>
  );
});
