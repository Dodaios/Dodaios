import { AgentSwatch } from "@/components/society/AgentSwatch";
import { useSocietyRoster } from "@/components/society/data";

/**
 * One of the user's agents, wearing the face it has everywhere else (roster,
 * agent chat, the agents' own "@" list). Extracted into its own module so
 * `ComposerTypeahead` loads society roster/companion artwork lazily only when
 * a teammate row is actually rendered.
 */
export function TeammateAvatar({ name }: { name: string }) {
  const roster = useSocietyRoster();
  const agent = roster.data?.agents.find((a) => a.name === name);
  return (
    <AgentSwatch
      agent={agent ?? ({ name } as Parameters<typeof AgentSwatch>[0]["agent"])}
      size={22}
      className="rounded-md"
    />
  );
}
