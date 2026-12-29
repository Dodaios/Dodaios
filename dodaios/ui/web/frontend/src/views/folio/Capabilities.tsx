/**
 * What a project can do today, on the charter's page: the capability map as a
 * plain list by area (dodaios/folio/capabilities.py, docs/folio.md "The
 * capability map").
 *
 * One section per area, each a quiet label over one bordered container, six
 * rows before "View all", the entry that changed last first. A row is a state
 * icon, the job in the user's words, and one quiet line of facts: whether it is
 * still found in the code (a stale entry is marked), whether the person worded
 * it, in how many of its places it was found, "x of n", and last when it came
 * onto the map or last changed. A click opens the entry over the list with where
 * it shows in the code, and the person's reword and "take off the map", which
 * asks once more first: a removed entry stays a tombstone that later rounds
 * never bring back, and nothing takes it back.
 *
 * Data: `capabilities` of `GET /api/folio`; the edits go to
 * `PUT` and `DELETE /api/folio/capabilities/{id}` (lib/folioBetsApi.ts).
 */
import { useState, type FormEvent } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { ArrowLeft, CircleCheck, CircleOff } from "lucide-react";
import { fill, useT } from "@/i18n";
import { useRunLocale } from "@/components/runs/format";
import { relativeTime } from "@/views/selfBuild/shared";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useFolio, type FolioActions } from "@/hooks/useFolio";
import type { FolioCapability, FolioProject } from "@/lib/folioApi";
import { folioBetsApi } from "@/lib/folioBetsApi";
import { cn } from "@/lib/utils";
import { CONTAINER, SECTION_HEAD } from "./Inbox";
import { ErrorLine, TextLink, joinFacts, tone } from "./parts";
import { capital, word, type Translate } from "./words";

/** The longest job and area the backend keeps (capabilities.py, JOB_LIMIT and AREA_LIMIT). */
const JOB_LIMIT = 160;
const AREA_LIMIT = 40;

/** When an entry last changed: its wording, area or evidence, else when it came onto the map. */
const changedAt = (entry: FolioCapability) => entry.updated_ms || entry.created_ms;

/**
 * The map's entries by area, the areas in the order the map holds them (an entry
 * without an area last), and in each area the entry that changed last first.
 */
export function byArea(entries: readonly FolioCapability[]): [string, FolioCapability[]][] {
  const areas = new Map<string, FolioCapability[]>();
  for (const entry of entries) areas.set(entry.area, [...(areas.get(entry.area) ?? []), entry]);
  return [...areas]
    .sort(([a], [b]) => Number(a === "") - Number(b === ""))
    .map(([area, held]): [string, FolioCapability[]] => [area, [...held].sort((a, b) => changedAt(b) - changedAt(a))]);
}

function facts(t: Translate, entry: FolioCapability): string {
  const found = entry.evidence.filter((item) => !item.gone).length;
  return joinFacts([
    entry.state === "stale" && t("folio.capabilities.stale"),
    entry.edited && t("folio.capabilities.edited"),
    entry.evidence.length > 0 && fill(t("folio.capabilities.found"), { n: found, total: entry.evidence.length }),
  ]);
}

/** The time a row ends with: when the entry last changed, else when it came onto the map; "" when the backend says neither. */
function when(t: Translate, entry: FolioCapability, locale: string): string {
  if (entry.updated_ms > entry.created_ms && entry.created_ms > 0) return fill(t("folio.row.updated"), { when: relativeTime(entry.updated_ms, locale) });
  const at = changedAt(entry);
  return at > 0 ? fill(t("folio.capabilities.added"), { when: relativeTime(at, locale) }) : "";
}

const stateIcon = (entry: FolioCapability) =>
  entry.state === "stale"
    ? tone(<CircleOff aria-hidden="true" />, "text-muted-foreground")
    : tone(<CircleCheck aria-hidden="true" />, "text-success");

export function CapabilitySections({ project, actions }: { project: FolioProject; actions: FolioActions }) {
  const t = useT();
  const locale = useRunLocale();
  const map = useFolio().data?.capabilities?.find((known) => known.project === project.key);
  const [whole, setWhole] = useState<ReadonlySet<string>>(new Set());
  const [opened, setOpened] = useState<string | null>(null);
  if (!map) return null;
  const areas = byArea(map.entries);
  const current = opened ? (map.entries.find((entry) => entry.id === opened) ?? null) : null;
  const partial = !map.complete && map.surfaces.of > 0;

  return (
    <div className="flex flex-col gap-7" data-testid="folio-capabilities">
      {areas.length === 0 ? (
        <section aria-labelledby="folio-capabilities-label" className="flex flex-col gap-2.5">
          <h3 id="folio-capabilities-label" className="px-1 text-body font-medium text-muted-foreground">
            {t("folio.capabilities.title")}
          </h3>
          <p className={cn(CONTAINER, "px-4 py-3.5 text-body text-muted-foreground")} data-testid="folio-capabilities-empty">
            {partial ? fill(t("folio.capabilities.partial"), { n: map.surfaces.sorted, total: map.surfaces.of }) : t("folio.capabilities.empty")}
          </p>
        </section>
      ) : (
        areas.map(([area, entries], index) => {
          const open = whole.has(area);
          const rows = open ? entries : entries.slice(0, SECTION_HEAD);
          const labelId = `folio-capabilities-area-${index}`;
          return (
            <section key={area || "none"} aria-labelledby={labelId} className="flex flex-col gap-2.5" data-testid="folio-capability-area" data-area={area}>
              <div className="flex items-baseline justify-between gap-3 px-1">
                <h3 id={labelId} className="text-body font-medium text-muted-foreground">
                  {area ? capital(area, locale) : t("folio.capabilities.no_area")}
                </h3>
                {entries.length > SECTION_HEAD && (
                  <TextLink
                    aria-expanded={open}
                    data-testid="folio-capabilities-view-all"
                    onClick={() =>
                      setWhole((before) => {
                        const next = new Set(before);
                        if (!next.delete(area)) next.add(area);
                        return next;
                      })
                    }
                  >
                    {t(open ? "folio.inbox.view_fewer" : "folio.inbox.view_all")}
                  </TextLink>
                )}
              </div>
              <ul className={cn(CONTAINER, "divide-y divide-border")}>
                {rows.map((entry) => (
                  <li key={entry.id}>
                    <button
                      type="button"
                      aria-haspopup="dialog"
                      data-testid="folio-capability"
                      data-id={entry.id}
                      data-state={entry.state}
                      onClick={() => setOpened(entry.id)}
                      className={cn(
                        "flex w-full items-start gap-3 px-4 py-3 text-left transition-colors hover:bg-secondary focus-visible:bg-secondary",
                        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
                      )}
                    >
                      <span className="mt-1 flex shrink-0">{stateIcon(entry)}</span>
                      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                        <span
                          className={cn("truncate text-title font-semibold", entry.state === "stale" ? "text-muted-foreground" : "text-foreground-strong")}
                          data-testid="folio-capability-job"
                        >
                          {entry.job}
                        </span>
                        <RowMeta facts={facts(t, entry)} when={when(t, entry, locale)} />
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          );
        })
      )}
      {areas.length > 0 && partial && (
        <p className="px-1 text-meta text-muted-foreground" data-testid="folio-capabilities-partial">
          {fill(t("folio.capabilities.partial"), { n: map.surfaces.sorted, total: map.surfaces.of })}
        </p>
      )}
      <Dialog.Root open={current !== null} onOpenChange={(open) => !open && setOpened(null)}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-50 bg-scrim/60" />
          <Dialog.Content
            data-testid="folio-capability-detail"
            data-id={current?.id}
            aria-describedby={undefined}
            className="fixed left-1/2 top-1/2 z-50 max-h-[calc(100vh-2rem)] w-[min(560px,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-lg bg-popover p-5 text-popover-foreground shadow-float focus-visible:outline-none"
          >
            {current && <EntryBody key={current.id} entry={current} actions={actions} locale={locale} onGone={() => setOpened(null)} />}
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </div>
  );
}

/** The row's quiet line: its facts give way first, the time it ends with always stands whole. */
function RowMeta({ facts: said, when: at }: { facts: string; when: string }) {
  if (!said && !at) return null;
  return (
    <span className="flex min-w-0 text-meta text-muted-foreground" data-testid="folio-capability-meta">
      {said && <span className="min-w-0 truncate">{said}</span>}
      {at && (
        <span className="shrink-0 whitespace-pre" data-testid="folio-capability-when">
          {said ? ` · ${at}` : at}
        </span>
      )}
    </span>
  );
}

function EntryBody({ entry, actions, locale, onGone }: { entry: FolioCapability; actions: FolioActions; locale: string; onGone: () => void }) {
  const t = useT();
  const key = `capability:${entry.id}`;
  const busy = actions.busy(key);
  const error = actions.error(key);
  const [editing, setEditing] = useState(false);
  // "Take off the map" asks once more: nothing brings a removed entry back.
  const [removing, setRemoving] = useState(false);
  const [job, setJob] = useState(entry.job);
  const [area, setArea] = useState(entry.area);

  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (!job.trim() || busy) return;
    if (job === entry.job && area === entry.area) {
      setEditing(false);
      return;
    }
    if (await actions.run(key, () => folioBetsApi.editCapability(entry.id, { job, area }))) setEditing(false);
  };
  const remove = async () => {
    if (await actions.run(key, () => folioBetsApi.removeCapability(entry.id))) onGone();
  };

  return (
    <>
      <Dialog.Close
        data-testid="folio-capability-back"
        className="-ml-1.5 inline-flex h-7 items-center gap-1.5 rounded-md px-1.5 text-meta text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <ArrowLeft aria-hidden className="h-3.5 w-3.5" />
        {t("folio.charter.back_to_list")}
      </Dialog.Close>
      <div className="mt-3 flex items-start gap-3">
        <span className="mt-1 flex shrink-0">{stateIcon(entry)}</span>
        <div className="min-w-0 flex-1">
          <Dialog.Title data-testid="folio-capability-detail-job" className="text-[17px] font-semibold leading-snug text-foreground-strong">
            {entry.job}
          </Dialog.Title>
          <p className="mt-1 text-meta text-muted-foreground" data-testid="folio-capability-detail-meta">
            {joinFacts([entry.area ? capital(entry.area, locale) : t("folio.capabilities.no_area"), facts(t, entry), when(t, entry, locale)])}
          </p>
        </div>
      </div>

      {entry.evidence.length > 0 && (
        <section className="mt-5 flex flex-col gap-1.5" data-testid="folio-capability-evidence">
          <h4 className="text-meta text-muted-foreground">{t("folio.capabilities.evidence")}</h4>
          <ul className="flex flex-col gap-1">
            {entry.evidence.map((item, index) => (
              <li key={`${item.path}-${item.text}-${index}`} className={cn("break-all font-mono text-sm", item.gone ? "text-muted-foreground line-through" : "text-foreground-secondary")}>
                {joinFacts([item.path, item.text])}
                {item.gone && <span className="sr-only"> ({t("folio.capabilities.gone")})</span>}
              </li>
            ))}
          </ul>
        </section>
      )}

      {error && (
        <ErrorLine className="mt-4" data-testid="folio-capability-error">
          {word(t, "capabilities.error", error)}
        </ErrorLine>
      )}

      {editing ? (
        <form className="mt-5 flex flex-col gap-2" data-testid="folio-capability-editor" onSubmit={(event) => void save(event)}>
          <Input
            value={job}
            maxLength={JOB_LIMIT}
            autoFocus
            aria-label={t("folio.capabilities.job")}
            data-testid="folio-capability-edit-job"
            onChange={(event) => setJob(event.target.value)}
          />
          <Input
            value={area}
            maxLength={AREA_LIMIT}
            aria-label={t("folio.capabilities.area")}
            placeholder={t("folio.capabilities.area")}
            data-testid="folio-capability-edit-area"
            onChange={(event) => setArea(event.target.value)}
          />
          <div className="flex flex-wrap items-center gap-2">
            <Button type="submit" disabled={busy || !job.trim()} data-testid="folio-capability-save">
              {t("folio.charter.save")}
            </Button>
            <Button
              type="button"
              variant="ghost"
              onClick={() => {
                setJob(entry.job);
                setArea(entry.area);
                setEditing(false);
              }}
            >
              {t("folio.charter.cancel")}
            </Button>
          </div>
        </form>
      ) : removing ? (
        <div className="mt-6 flex flex-col gap-2" data-testid="folio-capability-remove-ask">
          <p className="text-body text-foreground">{t("folio.capabilities.remove_ask")}</p>
          <div className="flex flex-wrap items-center gap-2">
            <Button type="button" variant="destructive" disabled={busy} data-testid="folio-capability-remove-confirm" onClick={() => void remove()}>
              {t("folio.capabilities.remove_confirm")}
            </Button>
            <Button type="button" variant="ghost" disabled={busy} data-testid="folio-capability-keep" onClick={() => setRemoving(false)}>
              {t("folio.capabilities.keep")}
            </Button>
          </div>
        </div>
      ) : (
        <div className="mt-6 flex flex-wrap items-center gap-2">
          <Button type="button" variant="outline" disabled={busy} data-testid="folio-capability-edit" onClick={() => setEditing(true)}>
            {t("folio.charter.edit")}
          </Button>
          <Button type="button" variant="ghost" disabled={busy} data-testid="folio-capability-remove" onClick={() => setRemoving(true)}>
            {t("folio.capabilities.remove")}
          </Button>
        </div>
      )}
    </>
  );
}
