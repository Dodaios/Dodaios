/**
 * Feature bets on the project's page: a new capability Folio proposes, as a
 * one-page case the person decides on, then a prototype, a trial, and kept or
 * removed by measured use (docs/folio.md, "Feature bets").
 *
 * In the list, bets are rows like every other piece of work:
 *
 * - "Bets", above the ideas: the bets that have not ended, newest first, one
 *   row each (at most three cases wait, and at most one bet is past its case).
 *   Without a charter in force the section opens with one row that invites the
 *   person to confirm one: bets are proposed inside a charter only.
 * - "Refused", folded: the candidates a hard limit of the charter stopped, each
 *   with the limit it crossed, newest first, six before "View all". A candidate
 *   a round refused for another reason (its source's evidence, a limit left
 *   unjudged) is not the charter's refusal and is not listed there.
 * - A bet that ended (kept, removed, not this, stopped) joins the history.
 *
 * A click opens the bet over the list: the decision right under the title
 * ("Build a prototype", "Not this" with the person's reason kept word for
 * word; later "Start the trial" and "Remove", and "End the trial" while one
 * runs), then the case as written, where
 * it came from (its candidate is read by its id, whichever round wrote it), the
 * nearest existing capability, the stage, the prototype or the trial with its
 * counts, and how it ended.
 *
 * The share of self-started work between upkeep, improvement and bets is one
 * control in the project's head, beside the mode (`SharesControl`). Those three
 * numbers are the only shares on the page; every other number is a count, "x of n".
 *
 * Data: `GET /api/folio/projects/{key}/bets` (lib/folioBetsApi.ts), read again
 * whenever the Folio page is (`folioKeys.all`). A backend without bets answers
 * 404, and nothing of bets is shown.
 */
import { useState, type FormEvent, type ReactNode } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { useQuery } from "@tanstack/react-query";
import {
  Archive,
  ArrowUpRight,
  CircleCheck,
  CircleDashed,
  CircleMinus,
  CircleSlash,
  Eraser,
  FlaskConical,
  ScrollText,
  ShieldX,
  SlidersHorizontal,
  Timer,
  Undo2,
} from "lucide-react";
import { fill, useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { folioKeys, type FolioActions } from "@/hooks/useFolio";
import type { FolioCapabilityMap, FolioProject, FolioRun } from "@/lib/folioApi";
import {
  BET_CASE_FIELDS,
  OPEN_STAGES,
  SHARE_KINDS,
  folioBetsApi,
  type BetStep,
  type FolioBet,
  type FolioBetsPage,
  type ShareKind,
} from "@/lib/folioBetsApi";
import type { Charter } from "@/lib/folioCharterApi";
import { refusedByCharter, type FolioOpportunity, type FolioOpportunityRound } from "@/lib/folioOpportunities";
import { cn } from "@/lib/utils";
import { relativeTime } from "@/views/selfBuild/shared";
import { Block, DetailHead, ErrorLine, PANE, TEXT_LINK, TextLink, joinFacts, tone } from "./parts";
import { capital, inkDay, timeOf, word, type Inbox, type InboxItem, type Translate } from "./words";

/** The longest reason a "not this" takes here: a sentence or two, kept word for word (bets.py keeps up to MAX_REASON_CHARS, 2,000). */
const MAX_REASON_CHARS = 600;

export function useBets(project: string) {
  return useQuery({
    queryKey: [...folioKeys.all, "bets", project] as const,
    queryFn: ({ signal }) => folioBetsApi.read(project, signal),
    retry: false,
  });
}

// ------------------------------------------------------------------ the rows

/** What bets add to the list: the open bets (and the charter's invitation), the refused candidates, the ended bets. */
export interface BetRows {
  open: InboxItem[];
  refused: InboxItem[];
  ended: InboxItem[];
}

const NO_ROWS: BetRows = { open: [], refused: [], ended: [] };
const newestFirst = (items: InboxItem[]) => [...items].sort((a, b) => timeOf(b) - timeOf(a));

/**
 * The rows bets add to one project's list. Nothing without the bets API (`page`
 * null or not read yet), except the refused candidates of an opportunity round,
 * which come with the page itself. Without a charter in force, the bets section
 * opens with a row that invites the person to confirm one.
 */
export function betRows(
  page: FolioBetsPage | null | undefined,
  charter: Charter | undefined,
  rounds: readonly FolioOpportunityRound[],
  project: string,
): BetRows {
  const refused = rounds
    .filter((round) => round.project === project)
    .flatMap((round) => round.candidates)
    .filter(refusedByCharter)
    .map((candidate): InboxItem => ({ key: `refused:${candidate.id}`, type: "refused", candidate }));
  if (!page) return { ...NO_ROWS, refused: newestFirst(refused) };
  const bets = page.bets.map((bet): InboxItem => ({ key: `bet:${bet.id}`, type: "bet", bet }));
  const open = newestFirst(bets.filter((item) => item.type === "bet" && OPEN_STAGES.includes(item.bet.stage)));
  const invite: InboxItem[] = charter && !charter.in_force ? [{ key: "bet-charter", type: "charter", state: charter.state }] : [];
  return {
    open: [...invite, ...open],
    refused: newestFirst(refused),
    ended: bets.filter((item) => item.type === "bet" && !OPEN_STAGES.includes(item.bet.stage)),
  };
}

/**
 * The list with bets in it: "Bets" and the folded "Refused" before the ideas,
 * the ended bets in the history by their time. Bets have no kind of work: a
 * list cut down to one kind holds none of them.
 */
export function withBets(list: Inbox, rows: BetRows, kind: string): Inbox {
  if (kind) return list;
  const groups: Inbox["groups"] = [];
  for (const group of list.groups) {
    if (group.id === "ideas") {
      groups.push({ id: "bets", items: rows.open }, { id: "refused", items: rows.refused });
    }
    groups.push(group.id === "past" ? { ...group, items: newestFirst([...group.items, ...rows.ended]) } : group);
  }
  return { groups, all: groups.flatMap((group) => group.items) };
}

/** A row of `rows` by its key; null once it left them. */
export function betItem(rows: BetRows, key: string): InboxItem | null {
  return [...rows.open, ...rows.refused, ...rows.ended].find((item) => item.key === key) ?? null;
}

/** A stage's icon: its shape and its colour together. */
const STAGE_ICON: Record<FolioBet["stage"], { node: ReactNode; ink: string }> = {
  case: { node: <CircleDashed aria-hidden="true" />, ink: "text-warning" },
  prototype: { node: <FlaskConical aria-hidden="true" />, ink: "text-accent" },
  trial: { node: <Timer aria-hidden="true" />, ink: "text-accent" },
  removing: { node: <Eraser aria-hidden="true" />, ink: "text-warning" },
  restoring: { node: <Undo2 aria-hidden="true" />, ink: "text-accent" },
  kept: { node: <CircleCheck aria-hidden="true" />, ink: "text-success" },
  removed: { node: <CircleMinus aria-hidden="true" />, ink: "text-muted-foreground" },
  dropped: { node: <CircleSlash aria-hidden="true" />, ink: "text-muted-foreground" },
  shelved: { node: <Archive aria-hidden="true" />, ink: "text-muted-foreground" },
};

export function stageIcon(bet: FolioBet): ReactNode {
  const look = STAGE_ICON[bet.stage];
  return tone(look.node, look.ink);
}

/** Where a bet stands, as the first fact of its row: the stage, and its counts where it has them. */
export function stageFact(t: Translate, bet: FolioBet): string {
  const stage = t(`folio.bets.stage.${bet.stage}`);
  if (bet.stage === "prototype") return t(bet.prototype.ready ? "folio.bets.row.prototype_ready" : "folio.bets.row.prototype_work");
  if (bet.stage === "trial") {
    return bet.trial.landed_ms > 0
      ? fill(t("folio.bets.row.trial_counts"), { n: bet.reading.count, total: bet.reading.of })
      : t("folio.bets.row.trial_work");
  }
  if ((bet.stage === "kept" || bet.stage === "removed") && bet.result.at_least > 0) {
    return joinFacts([stage, fill(t("folio.bets.counts"), { n: bet.result.count, total: bet.result.at_least })]);
  }
  return stage;
}

/** The row's time: its end, else for a case when it was written, else when it last moved. */
export function betWhen(t: Translate, bet: FolioBet, locale: string): string {
  const at = timeOf({ key: "", type: "bet", bet });
  if (!at) return "";
  const key = bet.stage === "case" ? "folio.bets.written" : bet.ended_ms ? "folio.bets.ended" : "folio.row.updated";
  return fill(t(key), { when: relativeTime(at, locale) });
}

/** How a row of bets looks in the list: an icon for its state, a title, one line of facts ending in its time. */
export function betRowLook(
  t: Translate,
  item: Extract<InboxItem, { type: "bet" | "charter" | "refused" }>,
  locale: string,
): { icon: ReactNode; state: string; title: string; meta: string; when: string } {
  if (item.type === "charter") {
    return {
      icon: tone(<ScrollText aria-hidden="true" />, "text-warning"),
      state: "",
      title: t("folio.bets.charter.title"),
      meta: t(`folio.charter.state.${item.state}`),
      when: "",
    };
  }
  if (item.type === "refused") {
    const { candidate } = item;
    return {
      icon: tone(<ShieldX aria-hidden="true" />, "text-muted-foreground"),
      state: t("folio.bets.refused.state"),
      title: candidate.title,
      meta: candidate.reason.limit ? fill(t("folio.bets.refused.crossed"), { what: candidate.reason.limit }) : "",
      when: candidate.at_ms ? fill(t("folio.row.created"), { when: relativeTime(candidate.at_ms, locale) }) : "",
    };
  }
  const { bet } = item;
  return {
    icon: stageIcon(bet),
    state: t(`folio.bets.stage.${bet.stage}`),
    title: bet.title,
    meta: joinFacts([stageFact(t, bet), bet.new_place && t("folio.bets.new_place")]),
    when: betWhen(t, bet, locale),
  };
}

// ------------------------------------------------------------------ a bet, over the list

/** The decisions that stop a bet or say no: quiet beside the one that takes it further. */
const STOPS: readonly BetStep[] = ["drop", "shelve", "end"];

/** The decisions the person can take at each stage, in the order they stand under the title. */
function stepsOf(bet: FolioBet): BetStep[] {
  switch (bet.stage) {
    case "case":
      return ["prototype", "drop"];
    case "prototype":
      return ["trial", "shelve"];
    case "trial":
      return ["end"];
    case "removing":
    case "removed":
      return ["restore"];
    default:
      return [];
  }
}

/** A trial measured by the uses the person reports, whose change has landed and whose days are not over. */
function takesUses(bet: FolioBet, now: number): boolean {
  return bet.stage === "trial" && bet.measure.kind === "uses" && bet.trial.landed_ms > 0 && now < bet.trial.deadline_ms;
}

/** The reason of a "not this", word for word, as bets.py keeps it on the bet's result. */
export function dropReason(bet: FolioBet): string {
  return bet.result.reason;
}

export function BetDetail({
  bet,
  page,
  project,
  actions,
  locale,
  rounds,
  map,
  runs,
  onOpenRun,
}: {
  bet: FolioBet;
  page: FolioBetsPage | null | undefined;
  project: FolioProject;
  actions: FolioActions;
  locale: string;
  rounds: readonly FolioOpportunityRound[];
  /** The project's capability map, when the backend sent one. */
  map: FolioCapabilityMap | undefined;
  /** The runs the page holds: a prototype is looked at through its run. */
  runs: readonly FolioRun[];
  onOpenRun: (id: string) => void;
}) {
  const t = useT();
  const key = `bet:${bet.id}`;
  const busy = actions.busy(key);
  const error = actions.error(key);
  const [refusing, setRefusing] = useState(false);
  const [reason, setReason] = useState("");
  const now = Date.now();
  const steps = stepsOf(bet);
  const decide = (step: BetStep, why?: string) => actions.run(key, () => folioBetsApi.decide(bet.id, step, why));
  const waitingOn = page && bet.stage === "case" && page.past_case.of > 0 && page.past_case.open >= page.past_case.of;

  const refuse = async (event: FormEvent) => {
    event.preventDefault();
    // Word for word: the reason goes as the person wrote it, only an empty one is not sent.
    if (!reason.trim() || busy) return;
    if (await decide("drop", reason)) {
      setRefusing(false);
      setReason("");
    }
  };

  return (
    <article className={PANE} data-testid="folio-bet" data-bet={bet.id} data-stage={bet.stage}>
      <DetailHead
        facts={joinFacts([t(`folio.bets.stage.${bet.stage}`), bet.new_place && t("folio.bets.new_place"), betWhen(t, bet, locale)])}
        title={
          <span className="flex items-start gap-3">
            <span className="mt-2 flex shrink-0">{stageIcon(bet)}</span>
            <span className="min-w-0">{bet.title}</span>
          </span>
        }
      >
        {(steps.length > 0 || takesUses(bet, now)) && !refusing && (
          <div className="flex flex-wrap items-center gap-2" data-testid="folio-bet-decision">
            {steps.map((step) => (
              <Button
                key={step}
                type="button"
                variant={STOPS.includes(step) ? "ghost" : "default"}
                disabled={busy || (step === "trial" && !bet.prototype.ready) || (step === "prototype" && Boolean(waitingOn))}
                data-testid={`folio-bet-${step}`}
                onClick={() => (step === "drop" ? setRefusing(true) : void decide(step))}
              >
                {t(`folio.bets.decide.${step}`)}
              </Button>
            ))}
            {takesUses(bet, now) && (
              <Button
                type="button"
                variant="outline"
                disabled={busy}
                data-testid="folio-bet-use"
                onClick={() => void actions.run(key, () => folioBetsApi.use(bet.id))}
              >
                {t("folio.bets.decide.use")}
              </Button>
            )}
          </div>
        )}
        {refusing && (
          <form className="flex flex-col gap-2" data-testid="folio-bet-refuse" onSubmit={(event) => void refuse(event)}>
            <Textarea
              value={reason}
              autoFocus
              rows={3}
              maxLength={MAX_REASON_CHARS}
              aria-label={t("folio.bets.decide.reason_label")}
              placeholder={t("folio.bets.decide.reason_hint")}
              data-testid="folio-bet-reason"
              onChange={(event) => setReason(event.target.value)}
            />
            <div className="flex flex-wrap items-center gap-2">
              <Button type="submit" disabled={busy || !reason.trim()} data-testid="folio-bet-drop-confirm">
                {t("folio.bets.decide.drop")}
              </Button>
              <Button
                type="button"
                variant="ghost"
                onClick={() => {
                  setRefusing(false);
                  setReason("");
                }}
              >
                {t("folio.bets.decide.cancel")}
              </Button>
            </div>
          </form>
        )}
        {bet.stage === "prototype" && !bet.prototype.ready && (
          <p className="text-body text-muted-foreground" data-testid="folio-bet-prototype-wait">
            {t("folio.bets.prototype_wait")}
          </p>
        )}
        {waitingOn && (
          <p className="text-body text-muted-foreground" data-testid="folio-bet-one-at-a-time">
            {fill(t("folio.bets.one_at_a_time"), { n: page.past_case.open, total: page.past_case.of })}
          </p>
        )}
        {bet.stage === "removing" && bet.removal.waits && (
          <p className="text-body text-warning" data-testid="folio-bet-removal-waits">
            {word(t, "bets.removal_waits", bet.removal.waits)}
          </p>
        )}
        {error && <ErrorLine data-testid="folio-bet-error">{word(t, "bets.error", error)}</ErrorLine>}
      </DetailHead>

      <Ending bet={bet} />
      <PrototypeBlock bet={bet} runs={runs} onOpenRun={onOpenRun} />
      <TrialBlock bet={bet} locale={locale} />

      <Block title={t("folio.bets.section.case")} testid="folio-bet-case">
        <dl className="flex flex-col gap-3">
          {BET_CASE_FIELDS.map((field) => (
            <Fact key={field} label={t(`folio.bets.field.${field}`)} testid={`folio-bet-field-${field}`}>
              {bet.case[field]}
            </Fact>
          ))}
          <Fact label={t("folio.bets.field.services")} testid="folio-bet-field-services">
            {bet.case.services.length > 0 ? bet.case.services.join(", ") : t("folio.bets.none")}
          </Fact>
          <Fact label={t("folio.bets.field.new_place")} testid="folio-bet-field-new_place">
            {t(bet.new_place ? "folio.bets.yes" : "folio.bets.no")}
          </Fact>
          <Fact label={t("folio.bets.field.switch")} testid="folio-bet-field-switch">
            <code className="font-mono text-sm">{bet.case.switch}</code>
          </Fact>
          <Fact label={t("folio.bets.field.measure")} testid="folio-bet-field-measure">
            {measureText(t, bet)}
          </Fact>
        </dl>
      </Block>

      <SourceBlock bet={bet} project={project} rounds={rounds} />
      <NearestBlock bet={bet} project={project} map={map} locale={locale} />
      <StageBlock bet={bet} locale={locale} />
    </article>
  );
}

function Fact({ label, testid, children }: { label: string; testid?: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5" data-testid={testid}>
      <dt className="text-meta text-muted-foreground">{label}</dt>
      <dd className="text-reading text-foreground">{children}</dd>
    </div>
  );
}

function measureText(t: Translate, bet: FolioBet): string {
  const { measure } = bet;
  if (!measure.kind) return t("folio.bets.none");
  const said = fill(t(`folio.bets.measure.${measure.kind}`), { n: measure.at_least, days: measure.days, what: measure.name });
  return bet.measure_fixed ? `${said} ${t("folio.bets.measure.fixed")}` : said;
}

/** How a bet ended, first under the decision: with its counts, and a "not this" with the person's reason word for word. */
function Ending({ bet }: { bet: FolioBet }) {
  const t = useT();
  if (OPEN_STAGES.includes(bet.stage)) return null;
  const code = bet.result.code || bet.stage;
  const reason = bet.stage === "dropped" ? dropReason(bet) : "";
  return (
    <Block title={t("folio.bets.section.result")} testid="folio-bet-result">
      <p className="text-foreground" data-testid="folio-bet-result-text" data-code={code}>
        {fill(word(t, "bets.result", code), { n: bet.result.count, total: bet.result.at_least, days: bet.result.days })}
      </p>
      {reason && (
        <figure className="mt-2 flex flex-col gap-1.5">
          <figcaption className="text-meta text-muted-foreground">{t("folio.bets.reason")}</figcaption>
          <blockquote className="whitespace-pre-wrap border-l-2 border-border-strong pl-3 text-foreground-secondary" data-testid="folio-bet-reason-kept">
            {reason}
          </blockquote>
        </figure>
      )}
    </Block>
  );
}

/** A prototype: how to look at it, and what it established. */
function PrototypeBlock({ bet, runs, onOpenRun }: { bet: FolioBet; runs: readonly FolioRun[]; onOpenRun: (id: string) => void }) {
  const t = useT();
  const proto = bet.prototype;
  if (!proto.run && !proto.branch) return null;
  const run = runs.find((known) => known.id === proto.run);
  const link = proto.pr && /^https?:\/\//.test(proto.pr.url) ? proto.pr.url : "";
  return (
    <Block title={t("folio.bets.section.prototype")} testid="folio-bet-prototype">
      <div className="flex flex-col gap-2">
        <p className="flex flex-wrap items-center gap-x-4 gap-y-1">
          {link ? (
            <a href={link} target="_blank" rel="noreferrer" className={TEXT_LINK} data-testid="folio-bet-look-pr">
              {fill(t("folio.bets.look_pr"), { number: proto.pr?.number ?? 0 })}
              <ArrowUpRight aria-hidden="true" />
            </a>
          ) : (
            proto.branch && (
              <span data-testid="folio-bet-look-branch">
                {t("folio.bets.look_branch")} <code className="font-mono text-sm">{proto.branch}</code>
              </span>
            )
          )}
          {run && !link && (
            <TextLink onClick={() => onOpenRun(run.id)} data-testid="folio-bet-look-run">
              {t("folio.bets.look_open")}
            </TextLink>
          )}
        </p>
        <p className="text-meta text-muted-foreground">{t("folio.bets.established")}</p>
        <p className="text-foreground" data-testid="folio-bet-established">
          {proto.established || t("folio.bets.established_none")}
        </p>
      </div>
    </Block>
  );
}

/** A trial: its measure, the counts so far and the date it ends. */
function TrialBlock({ bet, locale }: { bet: FolioBet; locale: string }) {
  const t = useT();
  if (!bet.trial_ms) return null;
  const landed = bet.trial.landed_ms > 0;
  const running = bet.stage === "trial";
  return (
    <Block title={t("folio.bets.section.trial")} testid="folio-bet-trial">
      <div className="flex flex-col gap-1">
        <p className="text-foreground">{measureText(t, bet)}</p>
        {landed ? (
          <p className="text-foreground" data-testid="folio-bet-trial-counts">
            {joinFacts([
              fill(t(running ? "folio.bets.trial.so_far" : "folio.bets.trial.counted"), { n: bet.reading.count, total: bet.reading.of }),
              bet.trial.deadline_ms > 0 &&
                fill(t(running ? "folio.bets.trial.ends" : "folio.bets.trial.ended"), { when: inkDay(bet.trial.deadline_ms, locale) }),
            ])}
          </p>
        ) : (
          running && <p className="text-muted-foreground">{t("folio.bets.trial.waits")}</p>
        )}
        {bet.reading.unreadable && running && (
          <p className="text-muted-foreground" data-testid="folio-bet-unreadable">
            {t("folio.bets.trial.unreadable")}
          </p>
        )}
      </div>
    </Block>
  );
}

/**
 * The move and the source the case was drafted from, or that the case was written
 * as it stands. The newest round the page holds names its candidate at once; one
 * from an earlier round is read by its id, so a prototype or a trial that outlives
 * its round still says where it came from.
 */
function SourceBlock({ bet, project, rounds }: { bet: FolioBet; project: FolioProject; rounds: readonly FolioOpportunityRound[] }) {
  const t = useT();
  const held = bet.opportunity ? rounds.flatMap((round) => round.candidates).find((known) => known.id === bet.opportunity) : undefined;
  const earlier = useQuery({
    queryKey: [...folioKeys.all, "opportunity", project.key, bet.opportunity] as const,
    queryFn: ({ signal }) => folioBetsApi.candidate(project.key, bet.opportunity, signal),
    enabled: Boolean(bet.opportunity) && !held,
    retry: false,
  });
  const candidate = held ?? earlier.data ?? undefined;
  const waiting = !candidate && Boolean(bet.opportunity) && earlier.isPending;
  return (
    <Block title={t("folio.bets.section.source")} testid="folio-bet-source">
      {!waiting && (
        <p className="text-foreground" data-testid="folio-bet-source-text">
          {candidate
            ? fill(t("folio.bets.came_from"), { source: word(t, "bets.source", candidate.source), what: word(t, "bets.move", candidate.move) })
            : t(bet.opportunity ? "folio.bets.came_from_round" : "folio.bets.written_case")}
        </p>
      )}
    </Block>
  );
}

/** The entry of the capability map nearest to the bet, so the person can judge whether it is really new. */
function NearestBlock({
  bet,
  project,
  map,
  locale,
}: {
  bet: FolioBet;
  project: FolioProject;
  map: FolioCapabilityMap | undefined;
  locale: string;
}) {
  const t = useT();
  const nearest = useQuery({
    queryKey: [...folioKeys.all, "nearest", project.key, bet.title] as const,
    queryFn: ({ signal }) => folioBetsApi.nearest(project.key, bet.title, signal),
    retry: false,
  });
  const found = nearest.data?.[0];
  const partial = map && !map.complete && map.surfaces.of > 0;
  return (
    <Block title={t("folio.bets.section.nearest")} testid="folio-bet-nearest">
      {nearest.isPending ? null : found ? (
        <p className="text-foreground" data-testid="folio-bet-nearest-entry" data-state={found.state}>
          <span className="font-medium">{found.job}</span>
          <span className="text-muted-foreground">
            {" · "}
            {joinFacts([found.area && capital(found.area, locale), found.state === "stale" && t("folio.capabilities.stale")])}
          </span>
        </p>
      ) : (
        <p className="text-muted-foreground" data-testid="folio-bet-nearest-none">
          {t(nearest.error ? "folio.bets.nearest_unknown" : "folio.bets.nearest_none")}
        </p>
      )}
      {partial && (
        <p className="mt-1 text-meta text-muted-foreground" data-testid="folio-bet-nearest-partial">
          {fill(t("folio.capabilities.partial"), { n: map.surfaces.sorted, total: map.surfaces.of })}
        </p>
      )}
    </Block>
  );
}

/** The stage, and every decision the person took on the bet, with its time. */
function StageBlock({ bet, locale }: { bet: FolioBet; locale: string }) {
  const t = useT();
  const lines = [
    { key: "opened", text: t("folio.bets.decided.opened"), at: bet.created_ms },
    ...bet.decisions.map((decision, index) => ({
      key: `${decision.step}-${index}`,
      text: word(t, "bets.decided", decision.step),
      at: decision.at_ms,
    })),
  ];
  return (
    <Block title={t("folio.bets.section.stage")} testid="folio-bet-stage">
      <p className="text-foreground">{t(`folio.bets.stage.${bet.stage}`)}</p>
      <ul className="mt-1 flex flex-col gap-0.5">
        {lines.map((line) => (
          <li key={line.key} className="text-meta text-muted-foreground" data-testid="folio-bet-decided">
            {joinFacts([line.text, line.at > 0 && relativeTime(line.at, locale)])}
          </li>
        ))}
      </ul>
    </Block>
  );
}

// ------------------------------------------------------------------ a refused candidate

/**
 * How a refusal stands, in words true to how the round ended it: a reshaped
 * candidate refused again is final; an original whose reshaping did not come back
 * stands as it is; one that was reshaped left a new version, judged on its own.
 */
function refusalStands(candidate: FolioOpportunity): string {
  const { reason } = candidate;
  if (candidate.reshaped_from) return reason.final ? "folio.bets.refused.final" : "";
  if (reason.reshaped_into) return "folio.bets.refused.reshaped";
  return reason.final ? "folio.bets.refused.stands" : "";
}

export function RefusedDetail({ candidate, locale }: { candidate: FolioOpportunity; locale: string }) {
  const t = useT();
  const limits = candidate.reason.limits.length > 0 ? candidate.reason.limits : [candidate.reason.limit].filter(Boolean);
  const stands = refusalStands(candidate);
  return (
    <article className={PANE} data-testid="folio-refused" data-candidate={candidate.id}>
      <DetailHead
        facts={joinFacts([
          t("folio.bets.refused.state"),
          candidate.at_ms > 0 && fill(t("folio.row.created"), { when: relativeTime(candidate.at_ms, locale) }),
        ])}
        title={candidate.title}
      />
      {candidate.text && (
        <Block title={t("folio.bets.refused.candidate")}>
          <p className="text-foreground">{candidate.text}</p>
          <p className="mt-1 text-meta text-muted-foreground">
            {fill(t("folio.bets.came_from"), { source: word(t, "bets.source", candidate.source), what: word(t, "bets.move", candidate.move) })}
          </p>
        </Block>
      )}
      <Block title={t(limits.length > 1 ? "folio.bets.refused.limits" : "folio.bets.refused.limit")} testid="folio-refused-limits">
        <ul className="flex flex-col gap-1">
          {limits.map((limit) => (
            <li key={limit} className="border-l-2 border-border-strong pl-3 text-foreground" data-testid="folio-refused-limit">
              {limit}
            </li>
          ))}
        </ul>
        {candidate.reason.code === "invert_limit" && (
          <p className="mt-2" data-testid="folio-refused-invert">
            {t("folio.bets.refused.invert")}
          </p>
        )}
        {candidate.reason.why && <p className="mt-2">{candidate.reason.why}</p>}
        {stands && (
          <p className="mt-2 text-meta text-muted-foreground" data-testid="folio-refused-final" data-stands={stands.split(".").pop()}>
            {t(stands)}
          </p>
        )}
      </Block>
    </article>
  );
}

// ------------------------------------------------------------------ the shares, in the project's head

/**
 * The share of the work Folio starts by itself, between upkeep, improvement and
 * bets: one control beside the mode. It reads "70 · 20 · 10"; a click opens the
 * three numbers, which must make 100, with the starts each share had lately.
 * Only with the bets API; nothing otherwise.
 */
export function SharesControl({ project, actions }: { project: FolioProject; actions: FolioActions }) {
  const t = useT();
  const query = useBets(project.key);
  const [open, setOpen] = useState(false);
  const shares = query.data?.shares;
  if (!shares) return null;
  const parts = SHARE_KINDS.map((kind) => shares.shares[kind]);
  const said = SHARE_KINDS.map((kind) => fill(t("folio.shares.part"), { what: t(`folio.shares.kind.${kind}`), n: shares.shares[kind] })).join(", ");
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger
        title={`${t("folio.shares.label")}: ${said}`}
        data-testid="folio-shares-open"
        className={cn(
          "inline-flex h-8 items-center gap-1.5 rounded-md px-2 text-body font-medium tabular-nums text-muted-foreground transition-colors [&>svg]:h-4 [&>svg]:w-4",
          "hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        )}
      >
        <SlidersHorizontal aria-hidden="true" />
        <span aria-hidden="true">{parts.join(" · ")}</span>
        <span className="sr-only">{`${t("folio.shares.label")}: ${said}`}</span>
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-scrim/60" />
        <Dialog.Content
          data-testid="folio-shares"
          aria-describedby={undefined}
          className="fixed left-1/2 top-1/2 z-50 max-h-[calc(100vh-2rem)] w-[min(440px,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-lg bg-popover p-5 text-popover-foreground shadow-float focus-visible:outline-none"
        >
          {open && <SharesForm key={parts.join("-")} project={project} page={query.data!} actions={actions} onDone={() => setOpen(false)} />}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function SharesForm({
  project,
  page,
  actions,
  onDone,
}: {
  project: FolioProject;
  page: FolioBetsPage;
  actions: FolioActions;
  onDone: () => void;
}) {
  const t = useT();
  const { shares } = page;
  const key = `shares:${project.key}`;
  const busy = actions.busy(key);
  const error = actions.error(key);
  const [values, setValues] = useState<Record<ShareKind, string>>(
    () => Object.fromEntries(SHARE_KINDS.map((kind) => [kind, String(shares.shares[kind])])) as Record<ShareKind, string>,
  );
  const numbers = Object.fromEntries(SHARE_KINDS.map((kind) => [kind, Number(values[kind])])) as Record<ShareKind, number>;
  const whole = SHARE_KINDS.every((kind) => /^\d{1,3}$/.test(values[kind].trim()) && numbers[kind] <= 100);
  const sum = whole ? SHARE_KINDS.reduce((total, kind) => total + numbers[kind], 0) : 0;
  const changed = SHARE_KINDS.some((kind) => numbers[kind] !== shares.shares[kind]);

  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (!whole || sum !== 100 || busy) return;
    if (await actions.run(key, () => folioBetsApi.setShares(project.key, numbers))) onDone();
  };

  return (
    <form className="flex flex-col gap-4" onSubmit={(event) => void save(event)}>
      <Dialog.Title className="text-[17px] font-semibold leading-snug text-foreground-strong">{t("folio.shares.label")}</Dialog.Title>
      <div className="flex flex-col gap-3">
        {SHARE_KINDS.map((kind) => (
          <label key={kind} className="flex items-center gap-3" data-testid={`folio-share-${kind}`}>
            <span className="flex min-w-0 flex-1 flex-col">
              <span className="text-body font-medium text-foreground">{t(`folio.shares.kind.${kind}`)}</span>
              <span className="text-meta text-muted-foreground" data-testid={`folio-share-starts-${kind}`}>
                {fill(t("folio.shares.starts"), { n: shares.starts[kind], total: shares.total, days: shares.days })}
              </span>
            </span>
            <Input
              value={values[kind]}
              inputMode="numeric"
              aria-label={t(`folio.shares.kind.${kind}`)}
              className="w-20 text-right tabular-nums"
              data-testid={`folio-share-input-${kind}`}
              onChange={(event) => setValues((old) => ({ ...old, [kind]: event.target.value }))}
            />
            <span className="text-meta text-muted-foreground">{t("folio.shares.of")}</span>
          </label>
        ))}
      </div>
      <p className={cn("text-meta", whole && sum === 100 ? "text-muted-foreground" : "text-destructive")} data-testid="folio-shares-sum">
        {whole ? fill(t("folio.shares.sum"), { n: sum }) : t("folio.shares.whole")}
      </p>
      {shares.too_few && (
        <p className="text-meta text-muted-foreground" data-testid="folio-shares-too-few">
          {fill(t("folio.shares.too_few"), { n: shares.total, needed: shares.needed, days: shares.days })}
        </p>
      )}
      {whole && numbers.bets === 0 && (
        <p className="text-meta text-muted-foreground" data-testid="folio-shares-no-discovery">
          {t("folio.shares.no_discovery")}
        </p>
      )}
      {error && <ErrorLine data-testid="folio-shares-error">{word(t, "bets.error", error)}</ErrorLine>}
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" disabled={busy || !whole || sum !== 100 || !changed} data-testid="folio-shares-save">
          {t("folio.shares.save")}
        </Button>
        <Dialog.Close asChild>
          <Button type="button" variant="ghost">
            {t("folio.shares.cancel")}
          </Button>
        </Dialog.Close>
      </div>
    </form>
  );
}
