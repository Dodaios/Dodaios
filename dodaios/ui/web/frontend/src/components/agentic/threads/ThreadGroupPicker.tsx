import { useState } from "react";
import { Command } from "cmdk";
import { ListTree, Plus } from "lucide-react";
import { THREAD_GROUP_NAME_MAX, type ThreadGroup } from "@/lib/threadGroupsApi";
import { cn } from "@/lib/utils";
import { fill, useT } from "@/i18n";
import { THREAD_GROUP_TINT } from "./threadGroupModel";

/** One line, as the backend stores a name. */
const oneLine = (text: string) => text.replace(/\s+/g, " ").trim();

/**
 * Picks the group a chat joins, in place of its menu's rows: the project's
 * groups, narrowed by typing, and a new one under the typed name. The arrow
 * keys and Enter work from the field.
 */
export function ThreadGroupPicker({ groups, current, onPick, onCreate }: {
  /** The project's groups, in sidebar order. */
  groups: readonly ThreadGroup[];
  /** The group the chat stands in now; it is not offered again. */
  current: string | null;
  onPick: (groupId: string) => void;
  onCreate: (name: string) => void;
}) {
  const t = useT();
  const [query, setQuery] = useState("");
  const name = oneLine(query);
  const fold = name.toLocaleLowerCase();
  const matches = groups.filter((group) => group.group_id !== current && group.name.toLocaleLowerCase().includes(fold));
  const taken = groups.some((group) => group.name.toLocaleLowerCase() === fold);
  const row = "flex min-h-8 cursor-pointer items-center gap-2.5 rounded-md px-2 py-1.5 text-sm data-[selected=true]:bg-secondary";
  return <Command shouldFilter={false} loop label={t("ide_threads.groups.pick")} data-testid="thread-group-picker">
    <Command.Input autoFocus value={query} maxLength={THREAD_GROUP_NAME_MAX} onValueChange={setQuery}
      placeholder={t(groups.length > 0 ? "ide_threads.groups.find_or_name" : "ide_threads.groups.name")}
      data-testid="thread-group-picker-input"
      className="mb-1 h-8 w-full rounded-md border border-border bg-background px-2 text-sm text-foreground outline-none placeholder:text-muted-foreground focus:border-border-strong" />
    <Command.List>
      {matches.map((group) => <Command.Item key={group.group_id} value={group.group_id} className={row}
        data-testid={`thread-group-pick-${group.group_id}`} onSelect={() => onPick(group.group_id)}>
        <ListTree aria-hidden className={cn("h-3.5 w-3.5 shrink-0", THREAD_GROUP_TINT[group.color])} strokeWidth={1.75} />
        <span className="min-w-0 flex-1 truncate">{group.name}</span>
        <span className="shrink-0 text-xs tabular-nums text-muted-foreground">{group.session_ids.length}</span>
      </Command.Item>)}
      {name && !taken && <Command.Item value="create" className={row} data-testid="thread-group-pick-new" onSelect={() => onCreate(name)}>
        <Plus aria-hidden className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
        <span className="min-w-0 flex-1 truncate">{fill(t("ide_threads.groups.create_named"), { group: name })}</span>
      </Command.Item>}
      {!name && matches.length === 0 && <p className="px-2 py-1.5 text-xs text-muted-foreground">{t("ide_threads.groups.name_hint")}</p>}
    </Command.List>
  </Command>;
}
