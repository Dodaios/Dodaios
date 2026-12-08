/**
 * A project's charter: who it is for, which jobs it takes off people, what it
 * stands for, its hard limits, and what it deliberately is not.
 *
 * The assistant drafts the five lists from the project's own files; every
 * drafted line shows the file and the passage it rests on. Nothing is in force
 * until the person confirms it, and the page says so in its first sentence.
 * The person can reword every line, remove one and add their own. Each of
 * those is one request that leaves a version waiting for their confirmation;
 * a confirmed charter stays in force until they confirm the change.
 *
 * Reached from the project's head (`CharterLink` in ProjectHead.tsx); it takes
 * the place of the project's list and reading pane until the person goes back.
 *
 * Data: `GET /api/folio/projects/{key}/charter` (lib/folioCharterApi.ts), read
 * again whenever the Folio page is (`folioKeys.all`).
 */
import { useId, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ScrollText } from "lucide-react";
import { fill, useT } from "@/i18n";
import { useRunLocale } from "@/components/runs/format";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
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
import { Block, DetailHead, ErrorLine, PANE, TextLink } from "./parts";
import { word } from "./words";

/** The longest line the backend keeps (dodaios/folio/charter.py, MAX_LINE_CHARS). */
const MAX_LINE_CHARS = 240;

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

export function CharterPage({ project, actions, onBack }: { project: FolioProject; actions: FolioActions; onBack: () => void }) {
  const t = useT();
  const query = useCharter(project.key);
  const key = `charter:${project.key}`;

  return (
    <div className="min-h-0 flex-1 overflow-y-auto" role="tabpanel" data-testid="folio-charter" data-project={project.key}>
      <div className={PANE}>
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
          <CharterBody charter={query.data} project={project} actions={actions} actionKey={key} />
        )}
      </div>
    </div>
  );
}

function CharterBody({
  charter,
  project,
  actions,
  actionKey,
}: {
  charter: Charter;
  project: FolioProject;
  actions: FolioActions;
  actionKey: string;
}) {
  const t = useT();
  const locale = useRunLocale();
  const busy = actions.busy(actionKey);
  const error = actions.error(actionKey);
  const waits = charter.state === "draft" || charter.state === "amendment";
  const amendment = charter.state === "amendment";
  const total = CHARTER_SECTIONS.reduce((sum, section) => sum + charter.sections[section].length, 0);

  const save = (section: CharterSection, change: (lines: CharterDraftLine[]) => CharterDraftLine[]) =>
    actions.run(actionKey, () => folioCharterApi.save(project.key, charter.stamp, withChange(charter, section, change)));

  const lead =
    charter.state === "confirmed"
      ? fill(t("folio.charter.lead.confirmed"), { when: relativeTime(charter.confirmed_ms, locale) })
      : t(`folio.charter.lead.${charter.state}`);

  return (
    <>
      <DetailHead facts={`${project.name} · ${t(`folio.charter.state.${charter.state}`)}`} title={t("folio.charter.title")}>
        <p className="text-reading text-foreground-secondary" data-testid="folio-charter-lead" data-state={charter.state}>
          {lead}
        </p>
        <div className="flex flex-wrap items-center gap-2">
          {waits && (
            <Button
              type="button"
              disabled={busy || total === 0}
              data-testid="folio-charter-confirm"
              onClick={() => void actions.run(actionKey, () => folioCharterApi.confirm(project.key, charter.stamp))}
            >
              {t(amendment ? "folio.charter.confirm_changes" : "folio.charter.confirm")}
            </Button>
          )}
          <Button
            type="button"
            variant={charter.state === "none" ? "default" : "outline"}
            disabled={busy}
            data-testid="folio-charter-draft"
            onClick={() => void actions.run(actionKey, () => folioCharterApi.draft(project.key))}
          >
            {busy ? t("folio.charter.working") : t(charter.state === "none" ? "folio.charter.draft" : "folio.charter.redraft")}
          </Button>
          {waits && (
            <Button
              type="button"
              variant="ghost"
              disabled={busy}
              data-testid="folio-charter-discard"
              onClick={() => void actions.run(actionKey, () => folioCharterApi.discard(project.key, charter.stamp))}
            >
              {t(amendment ? "folio.charter.discard_changes" : "folio.charter.discard")}
            </Button>
          )}
        </div>
        {error && <ErrorLine data-testid="folio-charter-action-error">{word(t, "charter.error", error)}</ErrorLine>}
        {charter.drafted_ms > 0 && (charter.drafted > 0 || charter.missing.length > 0) && (
          <p className="text-meta text-muted-foreground" data-testid="folio-charter-facts">
            {[
              charter.drafted > 0 && fill(t("folio.charter.kept"), { n: charter.kept, total: charter.drafted }),
              charter.missing.length > 0 &&
                fill(t("folio.charter.missing"), {
                  what: charter.missing.map((kind) => word(t, "charter.missing_kind", kind)).join(", "),
                }),
            ]
              .filter(Boolean)
              .join(" ")}
          </p>
        )}
      </DetailHead>
      {CHARTER_SECTIONS.map((section) => (
        <Section
          key={section}
          section={section}
          lines={charter.sections[section]}
          removed={charter.removed[section]}
          busy={busy}
          onSave={(change) => save(section, change)}
        />
      ))}
    </>
  );
}

function Section({
  section,
  lines,
  removed,
  busy,
  onSave,
}: {
  section: CharterSection;
  lines: CharterLine[];
  removed: CharterLine[];
  busy: boolean;
  onSave: (change: (lines: CharterDraftLine[]) => CharterDraftLine[]) => Promise<boolean>;
}) {
  const t = useT();
  const [fresh, setFresh] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const addId = useId();
  const title = t(`folio.charter.section.${section}.title`);

  const add = async () => {
    const words = fresh.trim();
    if (!words) return;
    if (await onSave((old) => [...old, { id: "", text: words }])) setFresh("");
  };

  return (
    <Block title={title} testid={`folio-charter-${section}`}>
      <p className="text-meta text-muted-foreground">{t(`folio.charter.section.${section}.hint`)}</p>
      {lines.length === 0 && removed.length === 0 && (
        <p className="mt-2 text-body text-muted-foreground" data-testid="folio-charter-empty">
          {t("folio.charter.empty")}
        </p>
      )}
      <ul className="mt-2 flex flex-col gap-3">
        {lines.map((line) =>
          editing === line.id ? (
            <li key={line.id}>
              <LineEditor
                line={line}
                busy={busy}
                label={fill(t("folio.charter.edit_label"), { what: title })}
                onCancel={() => setEditing(null)}
                onSave={async (words) => {
                  if (await onSave((old) => old.map((row) => (row.id === line.id ? { ...row, text: words } : row)))) setEditing(null);
                }}
              />
            </li>
          ) : (
            <li key={line.id} className="flex flex-col gap-1" data-testid="folio-charter-line" data-by={line.by} data-change={line.change}>
              <p className="text-reading text-foreground">
                {line.change && (
                  <span className="mr-2 rounded-full bg-secondary px-2 py-0.5 text-micro font-medium text-warning" data-testid="folio-charter-change">
                    {t(`folio.charter.change.${line.change}`)}
                  </span>
                )}
                {line.text}
              </p>
              <Evidence line={line} />
              <div className="flex flex-wrap items-center gap-x-4">
                <TextLink disabled={busy} data-testid="folio-charter-edit" onClick={() => setEditing(line.id)}>
                  {t("folio.charter.edit")}
                </TextLink>
                <TextLink
                  disabled={busy}
                  data-testid="folio-charter-remove"
                  onClick={() => void onSave((old) => old.filter((row) => row.id !== line.id))}
                >
                  {t("folio.charter.remove")}
                </TextLink>
              </div>
            </li>
          ),
        )}
      </ul>
      {removed.length > 0 && (
        <div className="mt-3 flex flex-col gap-1" data-testid="folio-charter-removed">
          <p className="text-meta font-medium text-warning">{t("folio.charter.removed")}</p>
          <ul className="flex flex-col gap-1">
            {removed.map((line) => (
              <li key={line.id} className="text-body text-muted-foreground">
                {line.text}
              </li>
            ))}
          </ul>
        </div>
      )}
      <form
        className="mt-3 flex flex-wrap items-center gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          void add();
        }}
      >
        <label htmlFor={addId} className="sr-only">
          {fill(t("folio.charter.add_label"), { what: title })}
        </label>
        <Input
          id={addId}
          value={fresh}
          maxLength={MAX_LINE_CHARS}
          className="min-w-[240px] flex-1"
          data-testid="folio-charter-add-text"
          placeholder={t("folio.charter.add_placeholder")}
          onChange={(event) => setFresh(event.target.value)}
        />
        <Button type="submit" variant="outline" disabled={busy || !fresh.trim()} data-testid="folio-charter-add">
          {t("folio.charter.add")}
        </Button>
      </form>
    </Block>
  );
}

/** Where a line comes from: the passage and its file, or the person. */
function Evidence({ line }: { line: CharterLine }) {
  const t = useT();
  if (line.by === "person") {
    return (
      <p className="text-meta text-muted-foreground" data-testid="folio-charter-yours">
        {t("folio.charter.yours")}
      </p>
    );
  }
  return (
    <figure className="flex flex-col gap-0.5" data-testid="folio-charter-evidence">
      <blockquote className="border-l-2 border-border-strong pl-3 text-meta text-foreground-secondary">{line.quote}</blockquote>
      <figcaption className="pl-3 font-mono text-meta text-muted-foreground">{line.file}</figcaption>
    </figure>
  );
}

function LineEditor({
  line,
  busy,
  label,
  onSave,
  onCancel,
}: {
  line: CharterLine;
  busy: boolean;
  label: string;
  onSave: (words: string) => Promise<void>;
  onCancel: () => void;
}) {
  const t = useT();
  const [words, setWords] = useState(line.text);
  return (
    <form
      className="flex flex-wrap items-center gap-2"
      data-testid="folio-charter-editor"
      onSubmit={(event) => {
        event.preventDefault();
        if (words.trim()) void onSave(words.trim());
      }}
    >
      <Input
        value={words}
        maxLength={MAX_LINE_CHARS}
        autoFocus
        aria-label={label}
        className="min-w-[240px] flex-1"
        data-testid="folio-charter-edit-text"
        onChange={(event) => setWords(event.target.value)}
      />
      <Button type="submit" disabled={busy || !words.trim()} data-testid="folio-charter-save">
        {t("folio.charter.save")}
      </Button>
      <Button type="button" variant="ghost" onClick={onCancel}>
        {t("folio.charter.cancel")}
      </Button>
    </form>
  );
}

/** The page before the charter arrives: bars where the title and the lists will be. */
function CharterSkeleton({ label }: { label: string }) {
  const bar = "rounded-md bg-secondary motion-safe:animate-pulse";
  return (
    <div role="status" aria-label={label} className="flex flex-col gap-4" data-testid="folio-charter-skeleton">
      <span className={cn(bar, "h-7 w-40")} />
      <span className={cn(bar, "h-4 w-2/3")} />
      {[0, 1, 2].map((row) => (
        <span key={row} className={cn(bar, "h-20")} />
      ))}
    </div>
  );
}
