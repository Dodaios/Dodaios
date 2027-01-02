/**
 * Command Center — the work side of the assistant in one place.
 *
 * Idea-to-project intake: a title and the idea become a normalized project
 * brief saved in the memory vault, and the composer text is one click away
 * in the chat. Below it, the WorkLedger briefing (missions, workflows and
 * whatever waits for a person) and the staged memory proposals, each
 * approvable or rejectable note by note — nothing enters memory unseen.
 */
import { useCallback, useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Loader2, Send, X } from "lucide-react";

import { fill, useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  decideProposal,
  fetchBriefing,
  fetchProposals,
  submitIntake,
  type MemoryProposal,
} from "@/lib/commandCenterApi";
import { writeComposerDraft } from "@/components/agentchat/composerDrafts";
import { useAgentChatStore } from "@/store/agentChat";
import { useEventStore } from "@/store/events";

const BRIEFING_KEY = ["command-center", "briefing"] as const;
const PROPOSALS_KEY = ["command-center", "proposals"] as const;

export function CommandCenterView() {
  const t = useT();
  const qc = useQueryClient();
  const [title, setTitle] = useState("");
  const [idea, setIdea] = useState("");
  const [tags, setTags] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  const briefing = useQuery({ queryKey: BRIEFING_KEY, queryFn: fetchBriefing, retry: 1 });
  const proposals = useQuery({ queryKey: PROPOSALS_KEY, queryFn: fetchProposals, retry: 1 });

  const intake = useCallback(async () => {
    if (busy || !title.trim() || !idea.trim()) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const tagList = tags.split(",").map((tag) => tag.trim()).filter(Boolean);
      const result = await submitIntake(title.trim(), idea.trim(), tagList);
      setTitle("");
      setIdea("");
      setTags("");
      setNotice(
        result.action === "existing"
          ? t("command_center.intake_existing")
          : t("command_center.intake_saved"),
      );
      // Hand the brief to the chat composer and go there — one click, no retype.
      writeComposerDraft(useAgentChatStore, null, {
        text: result.composer_text,
        choices: [],
      });
      useEventStore.getState().setActiveSection("chats");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }, [busy, title, idea, tags, t]);

  const decide = useCallback(
    async (proposal: MemoryProposal, decision: "approve" | "reject") => {
      try {
        await decideProposal(proposal.id, decision);
        await qc.invalidateQueries({ queryKey: PROPOSALS_KEY });
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      }
    },
    [qc],
  );

  useEffect(() => {
    void qc.invalidateQueries({ queryKey: BRIEFING_KEY });
  }, [qc]);

  const entries = briefing.data?.entries ?? [];
  const pending: MemoryProposal[] = proposals.data?.proposals ?? [];

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="command-center-view">
      <header className="flex items-center gap-3 border-b px-6 py-4">
        <h1 className="text-lg font-semibold">{t("command_center.title")}</h1>
        <p className="text-sm text-muted-foreground">{t("command_center.subtitle")}</p>
      </header>
      <ScrollArea className="min-h-0 flex-1">
        <div className="mx-auto flex max-w-3xl flex-col gap-8 px-6 py-6">
          <section className="flex flex-col gap-3">
            <h2 className="text-sm font-medium">{t("command_center.intake_title")}</h2>
            <Input
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              placeholder={t("command_center.intake_title_placeholder")}
              maxLength={300}
            />
            <Textarea
              value={idea}
              onChange={(event) => setIdea(event.target.value)}
              placeholder={t("command_center.intake_idea_placeholder")}
              rows={5}
              maxLength={8000}
            />
            <Input
              value={tags}
              onChange={(event) => setTags(event.target.value)}
              placeholder={t("command_center.intake_tags_placeholder")}
              maxLength={400}
            />
            <div className="flex items-center gap-3">
              <Button onClick={() => void intake()} disabled={busy || !title.trim() || !idea.trim()}>
                {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
                {t("command_center.intake_submit")}
              </Button>
              {notice && <span className="text-sm text-muted-foreground">{notice}</span>}
              {error && <span className="text-sm text-destructive">{error}</span>}
            </div>
          </section>

          <section className="flex flex-col gap-3">
            <h2 className="text-sm font-medium">{t("command_center.briefing_title")}</h2>
            {briefing.isLoading && (
              <p className="text-sm text-muted-foreground">{t("command_center.loading")}</p>
            )}
            {briefing.isError && (
              <p className="text-sm text-destructive">{t("command_center.unavailable")}</p>
            )}
            {briefing.data && entries.length === 0 && (
              <p className="text-sm text-muted-foreground">{t("command_center.empty_ledger")}</p>
            )}
            <ul className="flex flex-col gap-1">
              {entries.map((entry) => (
                <li
                  key={`${entry.kind}:${entry.ref_id}`}
                  className="flex items-baseline gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-accent/50"
                >
                  <span className="shrink-0 rounded bg-secondary px-1.5 py-0.5 text-xs text-muted-foreground">
                    {entry.kind}
                  </span>
                  <span className="min-w-0 flex-1 truncate">{entry.title}</span>
                  <span className="shrink-0 text-xs text-muted-foreground">{entry.state}</span>
                </li>
              ))}
            </ul>
          </section>

          <section className="flex flex-col gap-3">
            <h2 className="text-sm font-medium">
              {fill(t("command_center.proposals_title"), { count: pending.length })}
            </h2>
            {pending.length === 0 && !proposals.isLoading && (
              <p className="text-sm text-muted-foreground">{t("command_center.no_proposals")}</p>
            )}
            <ul className="flex flex-col gap-2">
              {pending.map((proposal) => (
                <li
                  key={proposal.id}
                  className="flex items-start gap-3 rounded-md border px-3 py-2"
                >
                  <div className="min-w-0 flex-1">
                    <p className="text-sm">{proposal.text}</p>
                    <p className="text-xs text-muted-foreground">
                      {proposal.kind} · {proposal.origin}
                    </p>
                  </div>
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={t("command_center.approve")}
                    onClick={() => void decide(proposal, "approve")}
                  >
                    <Check className="h-4 w-4" />
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={t("command_center.reject")}
                    onClick={() => void decide(proposal, "reject")}
                  >
                    <X className="h-4 w-4" />
                  </Button>
                </li>
              ))}
            </ul>
          </section>
        </div>
      </ScrollArea>
    </div>
  );
}
