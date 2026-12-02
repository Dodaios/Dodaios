/**
 * A proposal in the reading pane: what the assistant wants to do and why, the
 * claim it would test and how that would be measured, the critic's objection,
 * where it saw the problem, and the order the coding agent would get. The
 * decision (build it or discard it) stands right under the title.
 *
 * Also the form for an idea of the person's own, which opens in the same pane.
 */
import { useId, useState } from "react";
import { Check, ChevronRight } from "lucide-react";
import { fill, useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { FolioActions } from "@/hooks/useFolio";
import { aboveLevel, folioApi, type FolioProject, type FolioProposal } from "@/lib/folioApi";
import { cn } from "@/lib/utils";
import { relativeTime } from "@/views/selfBuild/shared";
import { Block, CODE_BOX, DetailHead, ErrorLine, PANE, TextLink, joinFacts } from "./parts";
import { waitsForSeal, word } from "./words";

export function ProposalDetail({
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
  const waits = waitsForSeal(proposal, project);

  return (
    <article
      className={PANE}
      data-testid="folio-proposal"
      data-proposal={proposal.id}
      data-state={proposal.state}
      data-objection={proposal.objection ? "true" : "false"}
    >
      <DetailHead
        facts={joinFacts([
          word(t, "kind", proposal.kind),
          word(t, "size", proposal.size),
          fill(t("folio.proposal.level"), { level: proposal.level }),
          word(t, "source", proposal.source),
          proposal.created_ms > 0 && fill(t("folio.proposal.written"), { when: relativeTime(proposal.created_ms, locale) }),
        ])}
        title={proposal.title}
      >
        {queued ? (
          <p className="flex items-center gap-2 text-body text-success" data-testid="folio-sealed">
            <Check aria-hidden="true" className="h-4 w-4 shrink-0" />
            {t("folio.proposal.queued")}
          </p>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2">
              {waits && (
                <Button
                  type="button"
                  disabled={busy}
                  title={t("folio.proposal.seal_title")}
                  data-testid="folio-seal"
                  onClick={() => void actions.run(sealKey, () => folioApi.seal(proposal.id))}
                >
                  {t("folio.proposal.seal")}
                </Button>
              )}
              <Button
                type="button"
                variant="ghost"
                disabled={busy}
                data-testid="folio-discard"
                onClick={() => void actions.run(discardKey, () => folioApi.discard(proposal.id))}
              >
                {t("folio.proposal.discard")}
              </Button>
            </div>
            {above && (
              <p className="text-body text-muted-foreground" data-testid="folio-above-level" data-above="true">
                {fill(t("folio.proposal.above"), { now: project.level.now })}
              </p>
            )}
            {proposal.rested && (
              <p className="text-body text-muted-foreground" data-testid="folio-proposal-rested">
                {t("folio.proposal.rested")}
              </p>
            )}
            {!waits && (
              <p className="text-body text-muted-foreground" data-testid="folio-starts-itself">
                {t("folio.proposal.auto")}
              </p>
            )}
          </>
        )}
        {error && <ErrorLine>{error}</ErrorLine>}
      </DetailHead>

      {proposal.why && (
        <Block title={t("folio.proposal.why")}>
          <p>{proposal.why}</p>
        </Block>
      )}

      {(proposal.hypothesis || proposal.measure) && (
        <Block title={t("folio.proposal.hypothesis")} testid="folio-hypothesis">
          {proposal.hypothesis && <p className="text-foreground">{proposal.hypothesis}</p>}
          {proposal.measure && (
            <p className="mt-2">
              <span className="font-medium text-foreground">{t("folio.proposal.measure")}:</span> {proposal.measure}
            </p>
          )}
        </Block>
      )}

      {proposal.objection && (
        <Block title={t("folio.proposal.objection")} tone="warning" testid="folio-objection" aria-label={t("folio.proposal.objection")}>
          <p>{proposal.objection}</p>
        </Block>
      )}

      {proposal.evidence.length > 0 && (
        <Block title={t("folio.proposal.evidence")}>
          <ul className="flex flex-col gap-1">
            {proposal.evidence.map((ref, index) => (
              <li key={`${ref}-${index}`} className="break-all font-mono text-sm">
                {ref}
              </li>
            ))}
          </ul>
        </Block>
      )}

      {proposal.note && <p className="text-body text-muted-foreground">{proposal.note}</p>}

      <div className="flex flex-col gap-3">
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
          <pre id={promptId} className={cn(CODE_BOX, "max-h-[480px] overflow-auto whitespace-pre-wrap")} data-testid="folio-prompt">
            {proposal.prompt || t("folio.proposal.prompt_none")}
          </pre>
        )}
      </div>
    </article>
  );
}

/** "Add my own idea": a title and the order for the coding agent, in the reading pane. */
export function OwnIdea({ project, actions, onClose }: { project: FolioProject; actions: FolioActions; onClose: () => void }) {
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
      className={PANE}
      data-testid="folio-idea-form"
      onSubmit={(event) => {
        event.preventDefault();
        void send();
      }}
    >
      <DetailHead title={t("folio.idea.open")} />
      <div className="flex flex-col gap-2">
        <label htmlFor={titleId} className="text-title font-semibold text-foreground-strong">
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
      <div className="flex flex-col gap-2">
        <label htmlFor={promptId} className="text-title font-semibold text-foreground-strong">
          {t("folio.idea.prompt_label")}
        </label>
        <Textarea
          id={promptId}
          value={prompt}
          rows={6}
          className="text-reading"
          data-testid="folio-idea-prompt"
          onChange={(event) => setPrompt(event.target.value)}
          placeholder={t("folio.idea.prompt_placeholder")}
        />
      </div>
      <div className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Button type="submit" disabled={actions.busy(key)} data-testid="folio-idea-send">
            {t("folio.idea.send")}
          </Button>
          <Button type="button" variant="ghost" onClick={onClose}>
            {t("folio.idea.cancel")}
          </Button>
        </div>
        {error && <ErrorLine>{error}</ErrorLine>}
      </div>
    </form>
  );
}
