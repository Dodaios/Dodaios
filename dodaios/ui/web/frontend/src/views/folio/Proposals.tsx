/**
 * A project's proposals, each one a leaf: what the assistant wants to do and
 * why, the claim it would test and how that would be measured, the critic's
 * objection in red ink in the margin, and the order the coding agent would
 * get. The person seals a leaf (the work is queued) or discards it. Above the
 * list: look for new work now, and add an idea of one's own.
 */
import { useId, useState } from "react";
import { fill, useT } from "@/i18n";
import type { FolioActions } from "@/hooks/useFolio";
import { aboveLevel, folioApi, type FolioProject, type FolioProposal } from "@/lib/folioApi";
import { relativeTime } from "@/views/selfBuild/shared";
import { WaxSeal } from "./ink";
import { word } from "./words";

export function ProposalLeaf({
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

  return (
    <li
      className="folio-leaf"
      data-testid="folio-proposal"
      data-proposal={proposal.id}
      data-state={proposal.state}
      data-objection={proposal.objection ? "true" : "false"}
    >
      <div className="folio-leaf__body">
        <p className="folio-leaf__kind">
          <span className="folio-chip folio-chip--ink">{word(t, "kind", proposal.kind)}</span>
          <span className="folio-quiet">{word(t, "source", proposal.source)}</span>
          {proposal.created_ms > 0 && (
            <span className="folio-quiet" title={new Date(proposal.created_ms).toLocaleString(locale)}>
              {fill(t("folio.proposal.written"), { when: relativeTime(proposal.created_ms, locale) })}
            </span>
          )}
        </p>
        <h4 className="folio-script folio-leaf__title">{proposal.title}</h4>
        {proposal.why && (
          <p className="folio-leaf__why">
            <span className="folio-label folio-label--inline">{t("folio.proposal.why")}</span> {proposal.why}
          </p>
        )}

        {(proposal.hypothesis || proposal.measure) && (
          <div className="folio-claim" data-testid="folio-hypothesis">
            {proposal.hypothesis && (
              <>
                <p className="folio-label">{t("folio.proposal.hypothesis")}</p>
                <p className="folio-script folio-claim__text">{proposal.hypothesis}</p>
              </>
            )}
            {proposal.measure && (
              <p className="folio-claim__measure">
                <span className="folio-label folio-label--inline">{t("folio.proposal.measure")}</span> {proposal.measure}
              </p>
            )}
          </div>
        )}

        {proposal.evidence.length > 0 && (
          <div className="folio-leaf__evidence">
            <p className="folio-label">{t("folio.proposal.evidence")}</p>
            <ul>
              {proposal.evidence.map((ref, index) => (
                <li key={`${ref}-${index}`} className="folio-mono">
                  {ref}
                </li>
              ))}
            </ul>
          </div>
        )}

        <button
          type="button"
          aria-expanded={promptOpen}
          aria-controls={promptId}
          data-testid="folio-prompt-toggle"
          onClick={() => setPromptOpen((open) => !open)}
          className="folio-link folio-leaf__prompt-toggle"
        >
          <span aria-hidden="true" className="folio-caret" data-open={promptOpen ? "true" : "false"} />
          {t(promptOpen ? "folio.proposal.prompt_hide" : "folio.proposal.prompt_show")}
        </button>
        {promptOpen && (
          <pre id={promptId} className="folio-inlay" data-testid="folio-prompt">
            {proposal.prompt || t("folio.proposal.prompt_none")}
          </pre>
        )}

        <p className="folio-leaf__facts">
          <span>{word(t, "size", proposal.size)}</span>
          <span data-testid="folio-proposal-level" data-above={above ? "true" : "false"}>
            {fill(t("folio.proposal.level"), { level: proposal.level })}
          </span>
        </p>
        {above && (
          <p className="folio-leaf__above" data-testid="folio-above-level">
            {fill(t("folio.proposal.above"), { now: project.level.now })}
          </p>
        )}
        {proposal.note && <p className="folio-quiet folio-leaf__note">{proposal.note}</p>}
      </div>

      {proposal.objection && (
        <aside className="folio-margin" data-testid="folio-objection" aria-label={t("folio.proposal.objection")}>
          <p className="folio-margin__label">{t("folio.proposal.objection")}</p>
          <p>{proposal.objection}</p>
        </aside>
      )}

      <div className="folio-leaf__foot">
        {queued ? (
          <p className="folio-leaf__sealed" data-testid="folio-sealed">
            <WaxSeal state="sealed" size={30} className="folio-press" />
            {t("folio.proposal.queued")}
          </p>
        ) : (
          <>
            {waits ? (
              <button
                type="button"
                disabled={busy}
                title={t("folio.proposal.seal_title")}
                data-testid="folio-seal"
                onClick={() => void actions.run(sealKey, () => folioApi.seal(proposal.id))}
                className="folio-wax-button"
              >
                <WaxSeal state="open" size={20} />
                {t("folio.proposal.seal")}
              </button>
            ) : (
              <p className="folio-quiet" data-testid="folio-starts-itself">
                {t("folio.proposal.auto")}
              </p>
            )}
            <button
              type="button"
              disabled={busy}
              data-testid="folio-discard"
              onClick={() => void actions.run(discardKey, () => folioApi.discard(proposal.id))}
              className="folio-ink-button"
            >
              {t("folio.proposal.discard")}
            </button>
          </>
        )}
        {error && (
          <p role="alert" className="folio-error">
            {error}
          </p>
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
      className="folio-idea"
      data-testid="folio-idea-form"
      onSubmit={(event) => {
        event.preventDefault();
        void send();
      }}
    >
      <label htmlFor={titleId} className="folio-label">
        {t("folio.idea.title_label")}
      </label>
      <input
        id={titleId}
        value={title}
        maxLength={160}
        autoFocus
        data-testid="folio-idea-title"
        onChange={(event) => setTitle(event.target.value)}
        placeholder={t("folio.idea.title_placeholder")}
        className="folio-field"
      />
      <label htmlFor={promptId} className="folio-label">
        {t("folio.idea.prompt_label")}
      </label>
      <textarea
        id={promptId}
        value={prompt}
        rows={4}
        data-testid="folio-idea-prompt"
        onChange={(event) => setPrompt(event.target.value)}
        placeholder={t("folio.idea.prompt_placeholder")}
        className="folio-field folio-field--area"
      />
      <div className="folio-row">
        <button type="submit" disabled={actions.busy(key)} data-testid="folio-idea-send" className="folio-wax-button">
          {t("folio.idea.send")}
        </button>
        <button type="button" onClick={onClose} className="folio-ink-button">
          {t("folio.idea.cancel")}
        </button>
      </div>
      {error && (
        <p role="alert" className="folio-error">
          {error}
        </p>
      )}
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
    <section className="folio-section" data-testid="folio-proposals" aria-labelledby="folio-proposals-title">
      <div className="folio-section__head">
        <h3 id="folio-proposals-title" className="folio-script folio-section__title">
          {t("folio.proposals.title")}
          {proposals.length > 0 && <span className="folio-section__count">{proposals.length}</span>}
        </h3>
        <div className="folio-row">
          <button
            type="button"
            disabled={actions.busy(scoutKey)}
            data-testid="folio-scout"
            onClick={() =>
              void actions.run(scoutKey, () => folioApi.scout(project.key)).then((done) => setAsked(done))
            }
            className="folio-ink-button"
          >
            {t("folio.scout.button")}
          </button>
          {!ideaOpen && (
            <button type="button" data-testid="folio-idea-open" onClick={() => setIdeaOpen(true)} className="folio-ink-button">
              {t("folio.idea.open")}
            </button>
          )}
        </div>
      </div>
      {scoutError ? (
        <p role="alert" className="folio-error">
          {scoutError}
        </p>
      ) : (
        asked && (
          <p role="status" className="folio-quiet" data-testid="folio-scout-sent">
            {t("folio.scout.sent")}
          </p>
        )
      )}
      {ideaOpen && <OwnIdea project={project} actions={actions} onClose={() => setIdeaOpen(false)} />}

      {proposals.length === 0 ? (
        <p className="folio-empty" data-testid="folio-proposals-empty">
          {t(project.blocked ? "folio.proposals.empty_blocked" : "folio.proposals.empty")}
        </p>
      ) : (
        <ul className="folio-leaves">
          {proposals.map((proposal) => (
            <ProposalLeaf key={proposal.id} proposal={proposal} project={project} actions={actions} locale={locale} />
          ))}
        </ul>
      )}
    </section>
  );
}
