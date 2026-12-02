/**
 * A project's proposals, each one a card: what the assistant wants to do and
 * why, the claim it would test and how that would be measured, the critic's
 * objection beside it, and the order the coding agent would get. The person
 * approves a proposal (the work is queued) or discards it. Above the list:
 * look for new work now, and add an idea of one's own.
 */
import { useId, useState } from "react";
import { Check, ChevronRight, Plus, Search, TriangleAlert } from "lucide-react";
import { fill, useT } from "@/i18n";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { FolioActions } from "@/hooks/useFolio";
import { aboveLevel, folioApi, type FolioProject, type FolioProposal } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { relativeTime } from "@/views/selfBuild/shared";
import { CARD, Empty, ErrorLine, Label, Section, TextLink } from "./parts";
import { word } from "./words";

export function ProposalCard({
  proposal,
  project,
  actions,
  locale,
}: {
  proposal: FolioProposal;
  project: FolioProject;
  actions: FolioActions;
  locale: string;
}) {
  const t = useT();
  const [promptOpen, setPromptOpen] = useState(false);
  const promptId = useId();
  const sealKey = `seal:${proposal.id}`;
  const discardKey = `discard:${proposal.id}`;
  const busy = actions.busy(sealKey) || actions.busy(discardKey);
  const error = actions.error(sealKey) || actions.error(discardKey);
  const queued = proposal.state === "queued";
  const above = aboveLevel(proposal, project);
  // Work above the project's level always waits for the person, whatever the mode says.
  const waits = !queued && (proposal.needs_seal || above);
  const claim = Boolean(proposal.hypothesis || proposal.measure);

  return (
    <li
      className={cn(CARD, "flex flex-col gap-4 p-5")}
      data-testid="folio-proposal"
      data-proposal={proposal.id}
      data-state={proposal.state}
      data-objection={proposal.objection ? "true" : "false"}
    >
      <div className="flex flex-wrap items-center gap-2">
        <Badge>{word(t, "kind", proposal.kind)}</Badge>
        <Badge variant="outline">{word(t, "size", proposal.size)}</Badge>
        <Badge variant={above ? "warning" : "outline"} data-testid="folio-proposal-level" data-above={above ? "true" : "false"}>
          {fill(t("folio.proposal.level"), { level: proposal.level })}
        </Badge>
        <p className="ml-auto flex flex-wrap gap-x-2 text-sm text-muted-foreground">
          <span>{word(t, "source", proposal.source)}</span>
          {proposal.created_ms > 0 && (
            <span title={new Date(proposal.created_ms).toLocaleString(locale)}>
              {fill(t("folio.proposal.written"), { when: relativeTime(proposal.created_ms, locale) })}
            </span>
          )}
        </p>
      </div>

      <div className="flex flex-col gap-2">
        <h4 className="text-lg font-semibold text-foreground-strong">{proposal.title}</h4>
        {proposal.why && (
          <div className="max-w-[100ch]">
            <Label>{t("folio.proposal.why")}</Label>
            <p className="text-base text-foreground-secondary">{proposal.why}</p>
          </div>
        )}
      </div>

      {(claim || proposal.objection) && (
        <div
          className={cn(
            "grid gap-3",
            claim && proposal.objection && "[@container_(min-width:900px)]:grid-cols-2",
          )}
        >
          {claim && (
            <div className="flex flex-col gap-3 rounded-md bg-secondary p-4" data-testid="folio-hypothesis">
              {proposal.hypothesis && (
                <div>
                  <Label>{t("folio.proposal.hypothesis")}</Label>
                  <p className="text-base text-foreground">{proposal.hypothesis}</p>
                </div>
              )}
              {proposal.measure && (
                <div>
                  <Label>{t("folio.proposal.measure")}</Label>
                  <p className="text-base text-foreground-secondary">{proposal.measure}</p>
                </div>
              )}
            </div>
          )}
          {proposal.objection && (
            <aside
              className="rounded-md bg-warning/[0.1] p-4"
              data-testid="folio-objection"
              aria-label={t("folio.proposal.objection")}
            >
              <p className="flex items-center gap-1.5 text-sm font-medium text-warning">
                <TriangleAlert aria-hidden="true" className="h-3.5 w-3.5 shrink-0" />
                {t("folio.proposal.objection")}
              </p>
              <p className="mt-1 text-base text-foreground">{proposal.objection}</p>
            </aside>
          )}
        </div>
      )}

      {proposal.evidence.length > 0 && (
        <div>
          <Label>{t("folio.proposal.evidence")}</Label>
          <ul className="mt-1 flex flex-col gap-0.5">
            {proposal.evidence.map((ref, index) => (
              <li key={`${ref}-${index}`} className="break-all font-mono text-sm text-foreground-secondary">
                {ref}
              </li>
            ))}
          </ul>
        </div>
      )}

      {proposal.note && <p className="text-sm text-muted-foreground">{proposal.note}</p>}

      <div className="flex flex-col gap-2">
        <TextLink
          aria-expanded={promptOpen}
          aria-controls={promptId}
          data-testid="folio-prompt-toggle"
          onClick={() => setPromptOpen((open) => !open)}
          className="self-start"
        >
          <ChevronRight aria-hidden="true" className={cn("transition-transform", promptOpen && "rotate-90")} />
          {t(promptOpen ? "folio.proposal.prompt_hide" : "folio.proposal.prompt_show")}
        </TextLink>
        {promptOpen && (
          <pre
            id={promptId}
            className="max-h-96 overflow-auto whitespace-pre-wrap rounded-md bg-secondary p-4 font-mono text-sm text-foreground-secondary"
            data-testid="folio-prompt"
          >
            {proposal.prompt || t("folio.proposal.prompt_none")}
          </pre>
        )}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3 border-t border-border pt-4">
        <div className="flex min-w-0 flex-1 basis-64 flex-col gap-1">
          {queued ? (
            <p className="flex items-center gap-1.5 text-base text-success" data-testid="folio-sealed">
              <Check aria-hidden="true" className="h-4 w-4 shrink-0" />
              {t("folio.proposal.queued")}
            </p>
          ) : (
            <>
              {above && (
                <p className="text-sm text-muted-foreground" data-testid="folio-above-level">
                  {fill(t("folio.proposal.above"), { now: project.level.now })}
                </p>
              )}
              {proposal.rested && (
                <p className="text-sm text-muted-foreground" data-testid="folio-proposal-rested">
                  {t("folio.proposal.rested")}
                </p>
              )}
              {!waits && (
                <p className="text-sm text-muted-foreground" data-testid="folio-starts-itself">
                  {t("folio.proposal.auto")}
                </p>
              )}
            </>
          )}
          {error && <ErrorLine>{error}</ErrorLine>}
        </div>
        {!queued && (
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              data-testid="folio-discard"
              onClick={() => void actions.run(discardKey, () => folioApi.discard(proposal.id))}
            >
              {t("folio.proposal.discard")}
            </Button>
            {waits && (
              <Button
                type="button"
                disabled={busy}
                title={t("folio.proposal.seal_title")}
                data-testid="folio-seal"
                onClick={() => void actions.run(sealKey, () => folioApi.seal(proposal.id))}
              >
                <Check aria-hidden="true" />
                {t("folio.proposal.seal")}
              </Button>
            )}
          </div>
        )}
      </div>
    </li>
  );
}

/** "Add my own idea": a title and the order for the coding agent. */
function OwnIdea({ project, actions, onClose }: { project: FolioProject; actions: FolioActions; onClose: () => void }) {
  const t = useT();
  const [title, setTitle] = useState("");
  const [prompt, setPrompt] = useState("");
  const [missing, setMissing] = useState(false);
  const key = `idea:${project.key}`;
  const titleId = useId();
  const promptId = useId();
  const error = missing ? t("folio.idea.missing") : actions.error(key);

  const send = async () => {
    if (!title.trim() || !prompt.trim()) {
      setMissing(true);
      return;
    }
    setMissing(false);
    const done = await actions.run(key, () => folioApi.propose(project.key, title.trim(), prompt.trim()));
    if (done) onClose();
  };

  return (
    <form
      className={cn(CARD, "flex flex-col gap-3 p-5")}
      data-testid="folio-idea-form"
      onSubmit={(event) => {
        event.preventDefault();
        void send();
      }}
    >
      <div className="flex flex-col gap-1.5">
        <label htmlFor={titleId} className="text-sm font-medium text-muted-foreground">
          {t("folio.idea.title_label")}
        </label>
        <Input
          id={titleId}
          value={title}
          maxLength={160}
          autoFocus
          data-testid="folio-idea-title"
          onChange={(event) => setTitle(event.target.value)}
          placeholder={t("folio.idea.title_placeholder")}
        />
      </div>
      <div className="flex flex-col gap-1.5">
        <label htmlFor={promptId} className="text-sm font-medium text-muted-foreground">
          {t("folio.idea.prompt_label")}
        </label>
        <Textarea
          id={promptId}
          value={prompt}
          rows={4}
          data-testid="folio-idea-prompt"
          onChange={(event) => setPrompt(event.target.value)}
          placeholder={t("folio.idea.prompt_placeholder")}
        />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" disabled={actions.busy(key)} data-testid="folio-idea-send">
          {t("folio.idea.send")}
        </Button>
        <Button type="button" variant="ghost" onClick={onClose}>
          {t("folio.idea.cancel")}
        </Button>
      </div>
      {error && <ErrorLine>{error}</ErrorLine>}
    </form>
  );
}

export function ProposalsSection({
  project,
  proposals,
  actions,
  locale,
}: {
  project: FolioProject;
  proposals: FolioProposal[];
  actions: FolioActions;
  locale: string;
}) {
  const t = useT();
  const [ideaOpen, setIdeaOpen] = useState(false);
  const [asked, setAsked] = useState(false);
  const scoutKey = `scout:${project.key}`;
  const scoutError = actions.error(scoutKey);

  return (
    <Section
      id="folio-proposals-title"
      testid="folio-proposals"
      title={t("folio.proposals.title")}
      count={proposals.length}
      actions={
        <>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={actions.busy(scoutKey)}
            data-testid="folio-scout"
            onClick={() => void actions.run(scoutKey, () => folioApi.scout(project.key)).then((done) => setAsked(done))}
          >
            <Search aria-hidden="true" />
            {t("folio.scout.button")}
          </Button>
          {!ideaOpen && (
            <Button type="button" variant="outline" size="sm" data-testid="folio-idea-open" onClick={() => setIdeaOpen(true)}>
              <Plus aria-hidden="true" />
              {t("folio.idea.open")}
            </Button>
          )}
        </>
      }
    >
      {scoutError ? (
        <ErrorLine>{scoutError}</ErrorLine>
      ) : (
        asked && (
          <p role="status" className="text-sm text-muted-foreground" data-testid="folio-scout-sent">
            {t("folio.scout.sent")}
          </p>
        )
      )}
      {ideaOpen && <OwnIdea project={project} actions={actions} onClose={() => setIdeaOpen(false)} />}

      {proposals.length === 0 ? (
        <Empty data-testid="folio-proposals-empty">
          {t(project.blocked ? "folio.proposals.empty_blocked" : "folio.proposals.empty")}
        </Empty>
      ) : (
        <ul className="flex flex-col gap-3">
          {proposals.map((proposal) => (
            <ProposalCard key={proposal.id} proposal={proposal} project={project} actions={actions} locale={locale} />
          ))}
        </ul>
      )}
    </Section>
  );
}
