import { useState } from "react";
import { Check, ChevronDown, ChevronRight, Loader2 } from "lucide-react";
import { AgentMark } from "@/components/agentic/AgentMark";
import { fill, useT } from "@/i18n";
import type { TeamThreadRow } from "@/lib/teamThreadsApi";
import { cn } from "@/lib/utils";

/**
 * A team thread's members in the sidebar, bundled under their team row so
 * multi-agent work stays compact and never floods the flat thread list.
 */

export type SidebarTeamMember = TeamThreadRow["members"][number];

/** Members shown before "Show more"; working, waiting and selected ones always show. */
const FOLDED_MEMBERS = 6;

/** Which members a long team list shows: the first ones plus every working, waiting or open member. */
export function visibleTeamMembers(
  members: readonly SidebarTeamMember[],
  openSessionId: string | null,
  all: boolean,
): SidebarTeamMember[] {
  if (all || members.length <= FOLDED_MEMBERS + 1) return [...members];
  return members.filter(
    (member, index) =>
      index < FOLDED_MEMBERS || member.working || member.waiting || (openSessionId !== null && member.session_id === openSessionId),
  );
}

/** The twisty at the start of a team row: folds its member list open or shut. */
export function TeamFoldToggle({ open, count, title, onToggle }: {
  open: boolean;
  count: number;
  title: string;
  onToggle: () => void;
}) {
  const t = useT();
  const label = fill(t(open ? "team_threads.hide_members" : "team_threads.show_members"), { count, title });
  return <button type="button" aria-expanded={open} aria-label={label} title={label} onClick={onToggle}
    data-testid="team-members-fold"
    className="absolute left-2 top-1/2 z-10 flex h-5 w-5 -translate-y-1/2 items-center justify-center rounded text-muted-foreground/80 transition-colors hover:bg-background/70 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
    {open ? <ChevronDown aria-hidden className="h-3.5 w-3.5" /> : <ChevronRight aria-hidden className="h-3.5 w-3.5" />}
  </button>;
}

/** Nested member rows under an expanded team row in the sidebar. */
export function ThreadTreeTeamMembers({
  team,
  openSessionId,
  agentOf,
  onOpenMember,
}: {
  team: TeamThreadRow;
  openSessionId: string | null;
  agentOf: ReadonlyMap<string, { agent: string; label: string }>;
  onOpenMember: (sessionId: string) => void;
}) {
  const t = useT();
  const [all, setAll] = useState(false);
  if (team.members.length === 0) return null;
  const shown = visibleTeamMembers(team.members, openSessionId, all);
  const hidden = team.members.length - shown.length;
  return <div role="group" aria-label={fill(t("team_threads.members_of"), { title: team.title })}
    data-testid={`team-tree-members-${team.team_id}`}
    className="relative mb-0.5 flex flex-col gap-px before:absolute before:bottom-1.5 before:left-[19px] before:top-0.5 before:w-px before:rounded-full before:bg-border">
    {shown.map((member) => {
      const selected = Boolean(openSessionId && member.session_id === openSessionId);
      const mark = agentOf.get(member.provider);
      const roleLabel = member.role ? t(`team_threads.member_role.${member.role}`) : "";
      const left = member.state === "left";
      const tooltip = [member.name, roleLabel, member.model].filter(Boolean).join(" · ");
      const status = member.waiting ? "waiting" : member.working ? "working" : left ? "left" : team.state === "done" ? "done" : "idle";
      return <button key={member.member_id} type="button" aria-current={selected ? "page" : undefined}
        disabled={!member.session_id}
        onClick={() => { if (member.session_id) onOpenMember(member.session_id); }}
        title={tooltip}
        data-testid={`team-tree-member-${member.member_id}`}
        data-status={status}
        style={{ paddingLeft: 32 }}
        className={cn(
          "group/member relative flex min-h-7 min-w-0 items-center gap-2 rounded-md py-0.5 pr-2 text-left text-[13px] transition-colors hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50",
          selected ? "bg-muted text-foreground-strong" : "text-foreground-secondary",
          left && "opacity-60",
        )}>
        <span className="flex h-3.5 w-3.5 shrink-0 items-center justify-center">
          {mark
            ? <AgentMark agent={mark.agent} label={mark.label} variant="plain" size="sm" />
            : <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-muted-foreground/60" />}
        </span>
        <span className={cn("min-w-0 flex-1 truncate", member.working && !member.waiting && !selected && "live-tool-shine")}>
          {member.name}
        </span>
        {roleLabel && <span className="shrink-0 rounded bg-secondary/70 px-1.5 py-px text-[10px] font-medium text-muted-foreground">
          {roleLabel}
        </span>}
        <span className="flex w-3.5 shrink-0 items-center justify-center">
          {member.waiting
            ? <span aria-label={t("team_threads.state.needs_input")} className="h-2 w-2 rounded-full bg-warning" />
            : member.working
              ? <Loader2 aria-label={t("team_threads.state.running")} className="h-3.5 w-3.5 animate-spin text-muted-foreground" />
              : !left && team.state === "done"
                ? <Check aria-label={t("team_threads.state.done")} className="h-3 w-3 text-success" />
                : null}
        </span>
      </button>;
    })}
    {(hidden > 0 || (all && team.members.length > FOLDED_MEMBERS + 1)) && <button type="button"
      onClick={() => setAll(!all)}
      className="flex min-h-6 items-center rounded-md pl-8 text-left text-[12px] text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
      {all ? t("ide_threads.show_less") : fill(t("ide_threads.show_more"), { count: hidden })}
    </button>}
  </div>;
}
