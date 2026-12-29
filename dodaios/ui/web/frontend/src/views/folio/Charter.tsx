/**
 * A project's charter: who it is for, which jobs it takes off people, what it
 * stands for, its hard limits, and what it deliberately is not.
 *
 * It reads like the rest of Folio, as one plain list in one column. At the top
 * the title with one quiet line of facts (whether anything is in force, how
 * many drafted lines were kept, when it changed) and the decision: confirm,
 * draft again, discard. Under it one field for a line of the person's own,
 * then a row of small buttons that picks one of the five lists, then the lists
 * themselves: a quiet label, one bordered container, one row per line, the
 * newest first. A row is a state icon, the line on one line, and one quiet
 * line of facts (where it comes from, when it got its words). Clicking a row
 * opens the line over the list, with the passage and the file it rests on and
 * the person's two actions on it: reword and remove.
 *
 * Nothing is in force until the person confirms it, and the line of facts
 * says so. Each change is one request that leaves a version waiting for their
 * confirmation; a confirmed charter stays in force until they confirm the
 * change. No toast: an action answers beside its own control.
 *
 * Reached from the project's head (`CharterLink` in ProjectHead.tsx); it takes
 * the place of the project's list until the person goes back.
 *
 * Data: `GET /api/folio/projects/{key}/charter` (lib/folioCharterApi.ts), read
 * again whenever the Folio page is (`folioKeys.all`).
 */
import { useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { useQuery } from "@tanstack/react-query";
import {
  ArrowLeft,
  ArrowUp,
  Ban,
  Boxes,
  Briefcase,
  CircleCheck,
  CircleDashed,
  CircleDot,
  CircleMinus,
  CirclePlus,
  Compass,
  LayoutList,
  ScrollText,
  ShieldAlert,
  Users,
} from "lucide-react";
import { fill, useT } from "@/i18n";
import { useRunLocale } from "@/components/runs/format";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { BrandedSelect } from "@/components/ui/select";
import { folioKeys, type FolioActions } from "@/hooks/useFolio";
import type { FolioProject } from "@/lib/folioApi";
import {
  CHARTER_SECTIONS,
  folioCharterApi,
  type Charter,
  type CharterDraftLine,
  type CharterLine,
  type CharterSection,
} from "@/lib/folioCharterApi";
import { cn } from "@/lib/utils";
import { relativeTime } from "@/views/selfBuild/shared";
import { CapabilitySections } from "./Capabilities";
import { CONTAINER, SECTION_HEAD } from "./Inbox";
import { COLUMN, ErrorLine, TextLink, joinFacts } from "./parts";
import { word, type Translate } from "./words";

/** The longest line the backend keeps (dodaios/folio/charter.py, MAX_LINE_CHARS). */
const MAX_LINE_CHARS = 240;
/** The most lines one list holds (charter.py, MAX_LINES); a line past it would be dropped unsaid. */
const MAX_LINES = 12;

const ALL = "all";
/** The capability map's pill: what the project can do today, by area (Capabilities.tsx). */
const CAN = "can";
type Pill = typeof ALL | CharterSection | typeof CAN;

/** A list's glyph, sized here so it reads the same on a pill and in the list picker's menu. */
const SECTION_ICON: Record<CharterSection, ReactNode> = {
  audience: <Users aria-hidden="true" className="h-4 w-4 shrink-0" />,
  jobs: <Briefcase aria-hidden="true" className="h-4 w-4 shrink-0" />,
  principles: <Compass aria-hidden="true" className="h-4 w-4 shrink-0" />,
  limits: <ShieldAlert aria-hidden="true" className="h-4 w-4 shrink-0" />,
  not: <Ban aria-hidden="true" className="h-4 w-4 shrink-0" />,
};

export function useCharter(project: string) {
  return useQuery({
    queryKey: [...folioKeys.all, "charter", project] as const,
    queryFn: ({ signal }) => folioCharterApi.read(project, signal),
    retry: false,
  });
}

/** The way to the charter, on the project's head. A dot says that something waits for the person. */
export function CharterLink({ project, open, onOpen }: { project: FolioProject; open: boolean; onOpen: () => void }) {
  const t = useT();
  const state = useCharter(project.key).data?.state;
  const waits = state === "draft" || state === "amendment";
  const says = state ? t(`folio.charter.state.${state}`) : "";
  return (
    <button
      type="button"
      aria-pressed={open}
      title={says || undefined}
      data-testid="folio-charter-open"
      data-state={state ?? ""}
      onClick={onOpen}
      className={cn(
        "inline-flex h-8 items-center gap-1.5 rounded-md px-2 text-body font-medium transition-colors [&>svg]:h-4 [&>svg]:w-4",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
        open ? "bg-secondary text-foreground-strong" : "text-muted-foreground hover:bg-secondary hover:text-foreground",
      )}
    >
      <ScrollText aria-hidden="true" />
      <span>{t("folio.charter.open")}</span>
      {waits && <span aria-hidden="true" className="h-2 w-2 rounded-full bg-warning" />}
      {says && <span className="sr-only">{says}</span>}
    </button>
  );
}

/** What the person sends back: every list as it stands, with one change applied. */
function withChange(
  charter: Charter,
  section: CharterSection,
  change: (lines: CharterDraftLine[]) => CharterDraftLine[],
): Record<CharterSection, CharterDraftLine[]> {
  const plain = (lines: CharterLine[]): CharterDraftLine[] => lines.map(({ id, text }) => ({ id, text }));
  return Object.fromEntries(
    CHARTER_SECTIONS.map((name) => [name, name === section ? change(plain(charter.sections[name])) : plain(charter.sections[name])]),
  ) as Record<CharterSection, CharterDraftLine[]>;
}

// ------------------------------------------------------------------ the rows

/** A row's key: a line by its id, a confirmed line that would go by its id under its own prefix. */
type RowKey = `line:${string}` | `gone:${string}`;

/** One row of a list: a line as it stands, or, in an amendment, a confirmed line that would go. */
export interface CharterRow {
  key: RowKey;
  section: CharterSection;
  line: CharterLine;
  /** A confirmed line that confirming the amendment would remove. */
  gone: boolean;
  /** When the row came to be what it is; 0 when that is not known. */
  at: number;
}

/**
 * A list's rows, the newest first: a line by the time it got its words, a line
 * that would go by the time the amendment was made. Lines of the same time keep
 * their order in the list, and a line without a time stands after the others.
 */
export function charterRows(charter: Charter, section: CharterSection): CharterRow[] {
  const rows: CharterRow[] = [
    ...charter.sections[section].map((line): CharterRow => ({ key: `line:${line.id}`, section, line, gone: false, at: line.at_ms })),
    ...charter.removed[section].map((line): CharterRow => ({ key: `gone:${line.id}`, section, line, gone: true, at: charter.changed_ms })),
  ];
  return rows
    .map((row, order) => ({ row, order }))
    .sort((a, b) => b.row.at - a.row.at || a.order - b.order)
    .map(({ row }) => row);
}

const tone = (node: ReactNode, ink: string) => <span className={cn("flex shrink-0 [&>svg]:h-4 [&>svg]:w-4", ink)}>{node}</span>;

interface RowLook {
  /** The state as an icon: its shape and its colour together. */
  icon: ReactNode;
  /** The same state in words, for a screen reader, when the line of facts does not say it. */
  state: string;
  meta: string;
}

/** How a row looks: its state, and one line of facts ending in its time. */
function rowLook(t: Translate, charter: Charter, row: CharterRow, locale: string, now: number): RowLook {
  const { line } = row;
  const source = line.by === "person" ? t("folio.charter.yours") : line.file;
  const when = row.at > 0 ? relativeTime(row.at, locale, now) : "";
  const time = when && (row.gone ? when : fill(t(`folio.charter.at.${line.by}`), { when }));
  if (row.gone) {
    return {
      icon: tone(<CircleMinus aria-hidden="true" />, "text-destructive"),
      state: "",
      meta: joinFacts([t("folio.charter.removed"), source, time]),
    };
  }
  if (charter.state === "amendment" && line.change) {
    const icon = line.change === "new" ? <CirclePlus aria-hidden="true" /> : <CircleDot aria-hidden="true" />;
    return { icon: tone(icon, "text-warning"), state: "", meta: joinFacts([t(`folio.charter.change.${line.change}`), source, time]) };
  }
  if (charter.state === "draft") {
    return { icon: tone(<CircleDashed aria-hidden="true" />, "text-warning"), state: t("folio.charter.line.waits"), meta: joinFacts([source, time]) };
  }
  return { icon: tone(<CircleCheck aria-hidden="true" />, "text-success"), state: t("folio.charter.line.in_force"), meta: joinFacts([source, time]) };
}

function Row({ row, look, onOpen }: { row: CharterRow; look: RowLook; onOpen: () => void }) {
  return (
    <li>
      <button
        type="button"
        aria-haspopup="dialog"
        data-testid="folio-charter-line"
        data-key={row.key}
        data-by={row.line.by}
        data-change={row.gone ? "removed" : row.line.change}
        onClick={onOpen}
        className={cn(
          "flex w-full items-start gap-3 px-4 py-3 text-left transition-colors hover:bg-secondary focus-visible:bg-secondary",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
        )}
      >
        <span className="mt-1 flex shrink-0" data-testid="folio-charter-line-icon">
          {look.icon}
        </span>
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span
            className={cn("truncate text-title font-semibold", row.gone ? "text-muted-foreground" : "text-foreground-strong")}
            data-testid="folio-charter-line-title"
          >
            {look.state && <span className="sr-only">{look.state}: </span>}
            {row.line.text}
          </span>
          {look.meta && (
            <span className="truncate text-meta text-muted-foreground" data-testid="folio-charter-line-meta">
              {look.meta}
            </span>
          )}
        </span>
      </button>
    </li>
  );
}

// ------------------------------------------------------------------ the page

/**
 * Where the last action started: its answer is said beside that control. An action on a line
 * names the row it came from, so its refusal is said in that line's detail and in no other.
 */
type Origin = "head" | "add" | RowKey;

export function CharterPage({ project, actions, onBack }: { project: FolioProject; actions: FolioActions; onBack: () => void }) {
  const t = useT();
  const query = useCharter(project.key);

  return (
    <div className="min-h-0 flex-1 overflow-y-auto" role="tabpanel" data-testid="folio-charter" data-project={project.key}>
      <div className={cn(COLUMN, "flex flex-col gap-5 pb-12 pt-5 [container-type:inline-size]")}>
        <TextLink onClick={onBack} className="self-start" data-testid="folio-charter-back">
          <ArrowLeft aria-hidden="true" />
          {t("folio.charter.back")}
        </TextLink>
        {query.isPending ? (
          <CharterSkeleton label={t("folio.charter.loading")} />
        ) : query.error || !query.data ? (
          <div role="alert" className="flex flex-col items-start gap-3" data-testid="folio-charter-error">
            <p className="text-reading text-foreground">
              {fill(t("folio.charter.error.load"), { detail: query.error?.message ?? "" })}
            </p>
            <Button type="button" variant="outline" disabled={query.isFetching} onClick={() => void query.refetch()}>
              {t("folio.error.retry")}
            </Button>
          </div>
        ) : (
          <CharterBody charter={query.data} project={project} actions={actions} />
        )}
      </div>
    </div>
  );
}

function CharterBody({ charter, project, actions }: { charter: Charter; project: FolioProject; actions: FolioActions }) {
  const t = useT();
  const locale = useRunLocale();
  const actionKey = `charter:${project.key}`;
  // Every change carries the stamp of what was read, so one runs at a time, wherever it started.
  const busy = actions.busy(actionKey);
  const [origin, setOrigin] = useState<Origin>("head");
  const error = actions.error(actionKey);
  const errorAt = (place: Origin) => (error && origin === place ? word(t, "charter.error", error) : "");
  const act = (place: Origin, call: () => Promise<unknown>) => {
    setOrigin(place);
    return actions.run(actionKey, call);
  };
  const save = (place: Origin, section: CharterSection, change: (lines: CharterDraftLine[]) => CharterDraftLine[]) =>
    act(place, () => folioCharterApi.save(project.key, charter.stamp, withChange(charter, section, change)));

  // The list the row of buttons shows; a list also becomes where the field adds a line.
  const [pill, setPill] = useState<Pill>(ALL);
  const [target, setTarget] = useState<CharterSection>("limits");
  const [whole, setWhole] = useState<ReadonlySet<CharterSection>>(new Set());
  const [opened, setOpened] = useState<string | null>(null);
  const now = Date.now();
  const rows = Object.fromEntries(CHARTER_SECTIONS.map((section) => [section, charterRows(charter, section)])) as Record<
    CharterSection,
    CharterRow[]
  >;
  // A line that left the charter (removed, discarded) gives way to the list.
  const current = opened ? (CHARTER_SECTIONS.flatMap((section) => rows[section]).find((row) => row.key === opened) ?? null) : null;
  const shown = pill === ALL ? CHARTER_SECTIONS : pill === CAN ? [] : [pill];

  return (
    <>
      <CharterHead
        charter={charter}
        project={project}
        busy={busy}
        working={busy && origin === "head"}
        error={errorAt("head")}
        act={act}
        locale={locale}
        now={now}
      />
      {/* The field adds a charter line; the capability map is not a charter list, so under its pill there is none. */}
      {pill !== CAN && (
        <AddLine
          charter={charter}
          target={target}
          onTarget={setTarget}
          busy={busy}
          error={errorAt("add")}
          onAdd={(section, text) => save("add", section, (old) => [...old, { id: "", text }])}
        />
      )}
      <div role="group" aria-label={t("folio.charter.lists")} className="flex flex-wrap gap-2" data-testid="folio-charter-pills">
        {([ALL, ...CHARTER_SECTIONS, CAN] as Pill[]).map((name) => {
          const on = name === pill;
          return (
            <button
              key={name}
              type="button"
              aria-pressed={on}
              data-testid="folio-charter-pill"
              data-section={name}
              onClick={() => {
                setPill(name);
                if (name !== ALL && name !== CAN) setTarget(name);
              }}
              className={cn(
                "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-body font-medium transition-colors [&>svg]:h-4 [&>svg]:w-4",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                on ? "border-accent text-accent" : "border-border text-muted-foreground hover:border-border-strong hover:text-foreground",
              )}
            >
              {name === ALL ? <LayoutList aria-hidden="true" /> : name === CAN ? <Boxes aria-hidden="true" /> : SECTION_ICON[name]}
              {name === ALL ? t("folio.charter.all") : name === CAN ? t("folio.capabilities.pill") : t(`folio.charter.section.${name}.short`)}
            </button>
          );
        })}
      </div>
      <div className="flex flex-col gap-7" data-testid="folio-charter-lists">
        {shown.map((section) => {
          const all = rows[section];
          const open = whole.has(section);
          const items = open ? all : all.slice(0, SECTION_HEAD);
          const labelId = `folio-charter-label-${section}`;
          return (
            <section key={section} aria-labelledby={labelId} className="flex flex-col gap-2.5" data-testid={`folio-charter-${section}`}>
              <div className="flex items-baseline justify-between gap-3 px-1">
                <h3 id={labelId} className="text-body font-medium text-muted-foreground">
                  {t(`folio.charter.section.${section}.title`)}
                </h3>
                {all.length > SECTION_HEAD && (
                  <TextLink
                    aria-expanded={open}
                    data-testid="folio-charter-view-all"
                    onClick={() =>
                      setWhole((before) => {
                        const next = new Set(before);
                        if (!next.delete(section)) next.add(section);
                        return next;
                      })
                    }
                  >
                    {t(open ? "folio.inbox.view_fewer" : "folio.inbox.view_all")}
                  </TextLink>
                )}
              </div>
              {all.length === 0 ? (
                <p className={cn(CONTAINER, "px-4 py-3.5 text-body text-muted-foreground")} data-testid="folio-charter-empty">
                  {t("folio.charter.empty")}
                </p>
              ) : (
                <ul className={cn(CONTAINER, "divide-y divide-border")}>
                  {items.map((row) => (
                    <Row key={row.key} row={row} look={rowLook(t, charter, row, locale, now)} onOpen={() => setOpened(row.key)} />
                  ))}
                </ul>
              )}
            </section>
          );
        })}
      </div>
      {(pill === ALL || pill === CAN) && <CapabilitySections project={project} actions={actions} />}
      <LineDetail
        row={current}
        charter={charter}
        locale={locale}
        now={now}
        busy={busy}
        error={current ? errorAt(current.key) : ""}
        onClose={() => setOpened(null)}
        onSave={(row, change) => save(row.key, row.section, change)}
      />
    </>
  );
}

// ------------------------------------------------------------------ the head

function CharterHead({
  charter,
  project,
  busy,
  working,
  error,
  act,
  locale,
  now,
}: {
  charter: Charter;
  project: FolioProject;
  busy: boolean;
  /** One of the head's own buttons is under way. */
  working: boolean;
  error: string;
  act: (place: Origin, call: () => Promise<unknown>) => Promise<boolean>;
  locale: string;
  now: number;
}) {
  const t = useT();
  const waits = charter.state === "draft" || charter.state === "amendment";
  const amendment = charter.state === "amendment";
  const total = CHARTER_SECTIONS.reduce((sum, section) => sum + charter.sections[section].length, 0);
  const when = (ms: number) => relativeTime(ms, locale, now);
  // What waits was made by the last draft itself, or changed by the person after it.
  const madeAt =
    charter.state === "confirmed"
      ? charter.confirmed_ms > 0 && fill(t("folio.charter.at.confirmed"), { when: when(charter.confirmed_ms) })
      : waits &&
        charter.changed_ms > 0 &&
        fill(t(charter.changed_ms === charter.drafted_ms ? "folio.charter.at.drafted" : "folio.charter.at.changed"), {
          when: when(charter.changed_ms),
        });
  const facts = joinFacts([
    project.name,
    t(`folio.charter.state.${charter.state}`),
    waits && t(`folio.charter.force.${charter.state}`),
    // What the last reading of the files kept stays said whatever came after it: a confirmation,
    // the person's edits, a discard. The line of what was not found below holds to the same rule.
    charter.drafted_ms > 0 && charter.drafted > 0 && fill(t("folio.charter.kept"), { n: charter.kept, total: charter.drafted }),
    madeAt,
  ]);
  const missing =
    charter.drafted_ms > 0 &&
    charter.missing.length > 0 &&
    fill(t("folio.charter.missing"), { what: charter.missing.map((kind) => word(t, "charter.missing_kind", kind)).join(", ") });

  return (
    <header className="flex flex-col gap-2" data-testid="folio-charter-head">
      <h2 className="text-page font-semibold text-foreground-strong">{t("folio.charter.title")}</h2>
      <p className="text-meta text-muted-foreground" data-testid="folio-charter-facts" data-state={charter.state}>
        {facts}
      </p>
      {missing && (
        <p className="text-meta text-muted-foreground" data-testid="folio-charter-missing">
          {missing}
        </p>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {waits && (
          <Button
            type="button"
            disabled={busy || total === 0}
            data-testid="folio-charter-confirm"
            onClick={() => void act("head", () => folioCharterApi.confirm(project.key, charter.stamp))}
          >
            {t(amendment ? "folio.charter.confirm_changes" : "folio.charter.confirm")}
          </Button>
        )}
        <Button
          type="button"
          variant={charter.state === "none" ? "default" : "outline"}
          disabled={busy}
          data-testid="folio-charter-draft"
          onClick={() => void act("head", () => folioCharterApi.draft(project.key))}
        >
          {working ? t("folio.charter.working") : t(charter.state === "none" ? "folio.charter.draft" : "folio.charter.redraft")}
        </Button>
        {waits && (
          <Button
            type="button"
            variant="ghost"
            disabled={busy}
            data-testid="folio-charter-discard"
            onClick={() => void act("head", () => folioCharterApi.discard(project.key, charter.stamp))}
          >
            {t(amendment ? "folio.charter.discard_changes" : "folio.charter.discard")}
          </Button>
        )}
      </div>
      {error && <ErrorLine data-testid="folio-charter-action-error">{error}</ErrorLine>}
    </header>
  );
}

// ------------------------------------------------------------------ the field

/**
 * The one field of the page: a line of the person's own. The list it goes to
 * is picked beside the send button and follows the row of buttons; the list's
 * one sentence of what belongs in it is the field's placeholder. Enter sends.
 */
function AddLine({
  charter,
  target,
  onTarget,
  busy,
  error,
  onAdd,
}: {
  charter: Charter;
  target: CharterSection;
  onTarget: (section: CharterSection) => void;
  busy: boolean;
  error: string;
  onAdd: (section: CharterSection, text: string) => Promise<boolean>;
}) {
  const t = useT();
  const [text, setText] = useState("");
  const [added, setAdded] = useState<CharterSection | null>(null);
  const title = (section: CharterSection) => t(`folio.charter.section.${section}.title`);
  const full = charter.sections[target].length >= MAX_LINES;
  // "It waits for your confirmation" holds only while something waits: a confirmation or a discard ends it.
  const waits = charter.state === "draft" || charter.state === "amendment";

  const send = async () => {
    const words = text.split(/\s+/).join(" ").trim();
    if (!words || busy || full) return;
    if (await onAdd(target, words)) {
      setText("");
      setAdded(target);
    }
  };
  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    void send();
  };
  // One sentence: Enter sends, and there is no second line.
  const onKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== "Enter" || event.nativeEvent.isComposing) return;
    event.preventDefault();
    void send();
  };

  return (
    <div className="flex flex-col gap-2">
      <form
        onSubmit={onSubmit}
        data-testid="folio-charter-add-form"
        className="flex flex-col rounded-2xl border border-border bg-card transition-colors focus-within:border-border-strong"
      >
        <textarea
          value={text}
          rows={2}
          maxLength={MAX_LINE_CHARS}
          aria-label={fill(t("folio.charter.add_label"), { what: title(target) })}
          placeholder={t(`folio.charter.section.${target}.hint`)}
          data-testid="folio-charter-add-text"
          onChange={(event) => {
            setText(event.target.value);
            setAdded(null);
          }}
          onKeyDown={onKey}
          className="w-full resize-none bg-transparent px-4 pt-3.5 text-reading text-foreground outline-none placeholder:text-muted-foreground"
        />
        <div className="flex items-center justify-between gap-2 px-2 pb-2">
          <BrandedSelect
            value={target}
            ariaLabel={t("folio.charter.add_list")}
            testId="folio-charter-add-list"
            className="h-8 w-auto max-w-[60%] bg-transparent px-2 py-0 text-body text-muted-foreground hover:bg-secondary [&>svg]:h-4 [&>svg]:w-4"
            options={CHARTER_SECTIONS.map((section) => ({ value: section, label: title(section), icon: SECTION_ICON[section] }))}
            onValueChange={(value) => {
              if ((CHARTER_SECTIONS as readonly string[]).includes(value)) onTarget(value as CharterSection);
              setAdded(null);
            }}
          />
          <button
            type="submit"
            disabled={!text.trim() || busy || full}
            aria-label={t("folio.charter.add")}
            title={t("folio.charter.add")}
            data-testid="folio-charter-add"
            className={cn(
              "inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground transition-colors",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:bg-secondary disabled:text-muted-foreground [&>svg]:h-4 [&>svg]:w-4",
            )}
          >
            <ArrowUp aria-hidden="true" />
          </button>
        </div>
      </form>
      {error ? (
        <ErrorLine className="px-1" data-testid="folio-charter-add-error">
          {error}
        </ErrorLine>
      ) : full ? (
        <p role="status" className="px-1 text-meta text-muted-foreground" data-testid="folio-charter-full">
          {fill(t("folio.charter.full"), { what: title(target), n: MAX_LINES })}
        </p>
      ) : (
        added &&
        waits && (
          <p role="status" className="px-1 text-meta text-muted-foreground" data-testid="folio-charter-added">
            {fill(t("folio.charter.added"), { what: title(added) })}
          </p>
        )
      )}
    </div>
  );
}

// ------------------------------------------------------------------ a line, over the list

function LineDetail({
  row,
  charter,
  locale,
  now,
  busy,
  error,
  onClose,
  onSave,
}: {
  /** The row to show; null closes the detail. */
  row: CharterRow | null;
  charter: Charter;
  locale: string;
  now: number;
  busy: boolean;
  error: string;
  onClose: () => void;
  onSave: (row: CharterRow, change: (lines: CharterDraftLine[]) => CharterDraftLine[]) => Promise<boolean>;
}) {
  const t = useT();
  return (
    <Dialog.Root open={row !== null} onOpenChange={(open) => !open && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-scrim/60" />
        <Dialog.Content
          data-testid="folio-charter-detail"
          data-key={row?.key}
          aria-describedby={undefined}
          className="fixed left-1/2 top-1/2 z-50 max-h-[calc(100vh-2rem)] w-[min(560px,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-lg bg-popover p-5 text-popover-foreground shadow-float focus-visible:outline-none"
        >
          {row && (
            <LineBody key={row.key} row={row} charter={charter} locale={locale} now={now} busy={busy} error={error} t={t} onSave={onSave} onClose={onClose} />
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function LineBody({
  row,
  charter,
  locale,
  now,
  busy,
  error,
  t,
  onSave,
  onClose,
}: {
  row: CharterRow;
  charter: Charter;
  locale: string;
  now: number;
  busy: boolean;
  error: string;
  t: Translate;
  onSave: (row: CharterRow, change: (lines: CharterDraftLine[]) => CharterDraftLine[]) => Promise<boolean>;
  onClose: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [words, setWords] = useState(row.line.text);
  const { line } = row;
  const look = rowLook(t, charter, row, locale, now);
  const section = t(`folio.charter.section.${row.section}.title`);

  const reword = async (event: FormEvent) => {
    event.preventDefault();
    const text = words.split(/\s+/).join(" ").trim();
    if (!text || busy) return;
    if (text === line.text) {
      setEditing(false);
      return;
    }
    if (await onSave(row, (old) => old.map((other) => (other.id === line.id ? { ...other, text } : other)))) setEditing(false);
  };
  const remove = async () => {
    if (await onSave(row, (old) => old.filter((other) => other.id !== line.id))) onClose();
  };

  return (
    <>
      <Dialog.Close
        data-testid="folio-charter-detail-back"
        className="-ml-1.5 inline-flex h-7 items-center gap-1.5 rounded-md px-1.5 text-meta text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <ArrowLeft aria-hidden className="h-3.5 w-3.5" />
        {t("folio.charter.back_to_list")}
      </Dialog.Close>

      <div className="mt-3 flex items-start gap-3">
        <span className="mt-1 flex shrink-0">{look.icon}</span>
        <div className="min-w-0 flex-1">
          <Dialog.Title
            data-testid="folio-charter-detail-text"
            className={cn("text-[17px] font-semibold leading-snug", row.gone ? "text-muted-foreground" : "text-foreground-strong")}
          >
            {look.state && <span className="sr-only">{look.state}: </span>}
            {line.text}
          </Dialog.Title>
          <p data-testid="folio-charter-detail-meta" className="mt-1 text-meta text-muted-foreground">
            {joinFacts([section, look.meta])}
          </p>
        </div>
      </div>

      {line.quote && (
        <figure className="mt-5 flex flex-col gap-1.5" data-testid="folio-charter-evidence">
          <figcaption className="text-meta text-muted-foreground">{t(`folio.charter.passage.${line.by}`)}</figcaption>
          <blockquote className="border-l-2 border-border-strong pl-3 text-body text-foreground-secondary">{line.quote}</blockquote>
          <p className="pl-3 font-mono text-meta text-muted-foreground">{line.file}</p>
        </figure>
      )}

      {error && (
        <ErrorLine className="mt-4" data-testid="folio-charter-line-error">
          {error}
        </ErrorLine>
      )}

      {!row.gone &&
        (editing ? (
          <form className="mt-5 flex flex-wrap items-center gap-2" data-testid="folio-charter-editor" onSubmit={(event) => void reword(event)}>
            <Input
              value={words}
              maxLength={MAX_LINE_CHARS}
              autoFocus
              aria-label={fill(t("folio.charter.edit_label"), { what: section })}
              className="min-w-[200px] flex-1"
              data-testid="folio-charter-edit-text"
              onChange={(event) => setWords(event.target.value)}
            />
            <Button type="submit" disabled={busy || !words.trim()} data-testid="folio-charter-save">
              {t("folio.charter.save")}
            </Button>
            <Button
              type="button"
              variant="ghost"
              onClick={() => {
                setWords(line.text);
                setEditing(false);
              }}
            >
              {t("folio.charter.cancel")}
            </Button>
          </form>
        ) : (
          <div className="mt-6 flex flex-wrap items-center gap-2">
            <Button type="button" variant="outline" disabled={busy} data-testid="folio-charter-edit" onClick={() => setEditing(true)}>
              {t("folio.charter.edit")}
            </Button>
            <Button type="button" variant="ghost" disabled={busy} data-testid="folio-charter-remove" onClick={() => void remove()}>
              {t("folio.charter.remove")}
            </Button>
          </div>
        ))}
    </>
  );
}

// ------------------------------------------------------------------ loading

/** The page before the charter arrives: quiet bars where the head, the field and the lists will be. */
function CharterSkeleton({ label }: { label: string }) {
  const bar = "rounded-md bg-secondary motion-safe:animate-pulse";
  return (
    <div role="status" aria-label={label} className="flex flex-col gap-4" data-testid="folio-charter-skeleton">
      <span className={cn(bar, "h-7 w-40")} />
      <span className={cn(bar, "h-4 w-2/3")} />
      <span className={cn(bar, "h-20")} />
      {[0, 1, 2].map((row) => (
        <span key={row} className={cn(bar, "h-14")} />
      ))}
    </div>
  );
}
