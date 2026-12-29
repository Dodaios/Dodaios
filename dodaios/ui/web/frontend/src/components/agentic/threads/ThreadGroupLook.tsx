import { useState } from "react";
import { THREAD_GROUP_COLORS, type ThreadGroup } from "@/lib/threadGroupsApi";
import { cn } from "@/lib/utils";
import { fill, useT } from "@/i18n";
import { useThreadGroupsStore } from "@/store/threadGroups";
import { ThreadMenuHeading } from "./ThreadPopover";
import { DEFAULT_THREAD_GROUP_ICON, THREAD_GROUP_ICONS, ThreadGroupIcon, type ThreadGroupIconName } from "./threadGroupIcons";
import { THREAD_GROUP_TINT } from "./threadGroupModel";
import { FOCUS_RING } from "./threadTreeParts";

/** The first emoji in what was typed or pasted; "" when there is none. */
export function firstEmoji(text: string): string {
  for (const { segment } of new Intl.Segmenter(undefined, { granularity: "grapheme" }).segment(text)) {
    if (/\p{Extended_Pictographic}|\p{Regional_Indicator}/u.test(segment)) return segment;
  }
  return "";
}

const TILE = "flex h-[30px] w-[30px] items-center justify-center rounded-md transition-colors hover:bg-secondary";

/**
 * A group's icon and colour, in place of its menu's rows. A pick shows in the
 * sidebar at once and leaves the panel open, so the two can be tried together.
 */
export function ThreadGroupLook({ group }: { group: ThreadGroup }) {
  const t = useT();
  const [typed, setTyped] = useState("");
  const current = group.icon || DEFAULT_THREAD_GROUP_ICON;
  const save = (changes: { icon?: string; color?: ThreadGroup["color"] }) => void useThreadGroupsStore.getState().update(group.group_id, changes);
  return <div data-testid="thread-group-look" className="p-1">
    <div role="radiogroup" aria-label={t("ide_threads.groups.color")} className="flex items-center gap-0.5">
      {THREAD_GROUP_COLORS.map((color) => <button key={color} type="button" role="radio" aria-checked={group.color === color}
        aria-label={t(`ide_threads.groups.color_${color || "none"}`)} title={t(`ide_threads.groups.color_${color || "none"}`)}
        data-testid={`thread-group-color-${color || "none"}`} onClick={() => save({ color })}
        className={cn(TILE, THREAD_GROUP_TINT[color], FOCUS_RING, group.color === color && "bg-secondary")}>
        <span aria-hidden className="h-3.5 w-3.5 rounded-full bg-current" />
      </button>)}
    </div>
    <ThreadMenuHeading>{t("ide_threads.groups.icon")}</ThreadMenuHeading>
    <div role="radiogroup" aria-label={t("ide_threads.groups.icon")} className="grid grid-cols-8 gap-0.5">
      {(Object.keys(THREAD_GROUP_ICONS) as ThreadGroupIconName[]).map((icon) => <button key={icon} type="button" role="radio" aria-checked={current === icon}
        aria-label={fill(t("ide_threads.groups.icon_named"), { icon })} title={icon}
        data-testid={`thread-group-icon-${icon}`} onClick={() => save({ icon })}
        className={cn(TILE, FOCUS_RING, current === icon && "bg-secondary")}>
        <ThreadGroupIcon group={{ icon, color: group.color }} />
      </button>)}
    </div>
    <input value={typed} aria-label={t("ide_threads.groups.emoji")} placeholder={t("ide_threads.groups.emoji")} data-testid="thread-group-emoji"
      onChange={(event) => {
        const icon = firstEmoji(event.target.value);
        // Only an emoji is taken, and then the field is ready for the next one.
        setTyped(icon ? "" : event.target.value);
        if (icon) save({ icon });
      }}
      className="mt-2 h-8 w-full rounded-md border border-border bg-background px-2 text-sm text-foreground outline-none placeholder:text-muted-foreground focus:border-border-strong" />
  </div>;
}
