import { lazy, Suspense, type RefObject } from "react";
import { FileText, Folder, Plug, UserRound } from "lucide-react";
import { NodeTypeIcon } from "@/components/nodes/NodeTypeIcon";
import { nodeHueStyle } from "@/components/nodes/nodeTheme";
import { useT } from "@/i18n";
import { CommandMark, ComposerMenu, MenuHeading, MenuLine, ToolMark } from "./ComposerMenu";
import { serviceIconRow } from "./toolChoices";
import { groupRuns, itemHint, type TypeaheadItem } from "./typeahead";

const TeammateAvatar = lazy(() =>
  import("./TeammateAvatar").then((module) => ({ default: module.TeammateAvatar })),
);
const FileTypeIcon = lazy(() =>
  import("../agentic/sidePanel/explorer/FileTypeIcon").then((module) => ({ default: module.FileTypeIcon })),
);

export function ComposerTypeahead({
  anchorRef, open, trigger, items, loading, activeIndex, onHover, onPick,
}: {
  anchorRef: RefObject<HTMLElement | null>;
  open: boolean;
  trigger: string | null;
  items: TypeaheadItem[];
  loading: boolean;
  activeIndex: number;
  onHover: (index: number) => void;
  onPick: (item: TypeaheadItem) => void;
}) {
  const t = useT();
  if (!open || !trigger) return null;

  // Keep the provider's ranking. Headings never take up a keyboard index.
  const selected = items[activeIndex];
  const syntax = selected?.argument_hint && trigger + selected.value + " " + selected.argument_hint;
  let runningIndex = 0;
  return <ComposerMenu anchorRef={anchorRef} testId="composer-typeahead" trigger={trigger}
    activeIndex={activeIndex} label={t("agent_chat.typeahead_label")} usage={syntax}>
    {!items.length && <div className="px-2 py-2 text-muted-foreground" role="status" data-testid="composer-typeahead-empty">
      {loading ? t("agent_chat.typeahead_loading") : t("agent_chat.typeahead_empty")}
    </div>}
    {groupRuns(items).map((run, runIndex) => {
      const heading = groupLabel(run.group, t);
      return <div className="composer-menu-group" key={run.group + runIndex} role="group" aria-label={heading}>
        <MenuHeading>{heading}</MenuHeading>
        {run.items.map((item) => {
          const index = runningIndex++;
          const active = index === activeIndex;
          const token = trigger + item.value;
          const { name, hint } = rowText(item, token, t);
          const usage = item.argument_hint && token + " " + item.argument_hint;
          const title = [usage || token, item.kind === "file" || item.kind === "folder" ? "" : item.hint]
            .filter(Boolean).join(" · ");
          return <div key={item.group + ":" + item.value} className="composer-menu-row"
            role="option" aria-selected={active} title={title} data-kind={item.kind}
            data-index={index} data-testid="composer-typeahead-item"
            onMouseMove={() => { if (!active) onHover(index); }} onClick={() => onPick(item)}>
            <MenuLine icon={<Mark item={item} />} name={name} hint={hint} />
            {["agent", "capability", "command", "file", "folder", "skill"].includes(item.kind) &&
              <span data-testid="composer-typeahead-kind" className="sr-only">{t(`agent_chat.typeahead_kind_${item.kind}`)}</span>}
          </div>;
        })}
      </div>;
    })}
  </ComposerMenu>;
}

function Mark({ item }: { item: TypeaheadItem }) {
  if (item.nodeType) return <span style={nodeHueStyle(item.nodeType)} className="text-[hsl(var(--node-hue))]">
    <NodeTypeIcon type={item.nodeType} className="h-[19px] w-[19px]" />
  </span>;
  if (item.choice) return <ToolMark row={item.choice} />;
  if (item.group === "teammates") return <Suspense fallback={<UserRound size={18} />}>
    <TeammateAvatar name={item.label} />
  </Suspense>;
  if (item.kind === "file") return <Suspense fallback={<FileText size={18} />}>
    <FileTypeIcon path={item.value} className="h-[18px] w-[18px]" />
  </Suspense>;
  if (item.kind === "folder") return <Folder size={19} strokeWidth={1.65} className="text-[hsl(var(--node-docs))]" />;
  if (item.group === "plugins" || item.kind === "capability" ||
      (item.group === "cli" && item.value.includes(":"))) {
    const [prefix, id] = item.value.split(":");
    const brand = prefix === "plugin" || prefix === "cli" ? id : prefix;
    const source = prefix === "cli" ? "cli" : "plugin";
    return brand ? <ToolMark row={serviceIconRow(source, brand, brand)} /> : <Plug size={18} />;
  }
  return <CommandMark name={item.value} kind={item.kind} />;
}

function rowText(item: TypeaheadItem, token: string, t: (key: string) => string) {
  if (item.kind === "file" || item.kind === "folder") {
    const path = item.value.replace(/\/$/, "");
    const cut = path.lastIndexOf("/") + 1;
    return { name: path.slice(cut), hint: path.slice(0, cut) };
  }
  if (item.group === "teammates") return { name: token, hint: item.hint };
  if (item.nodeType || item.choice) {
    return { name: item.label, hint: item.hint };
  }
  return { name: token, hint: itemHint(item, t) };
}

function groupLabel(group: string, t: (key: string) => string): string {
  if (group.startsWith("tool:")) return t("chat_tools." + group.slice(5));
  if (group === "teammates") return t("nav.agents");
  if (group === "nodes") return t("nodes.title");
  if (group === "ide") return t("ide_command_menu.actions");
  if (["project", "account", "plugins", "cli", "jarvis", "agents", "files"].includes(group)) {
    return t(`agent_chat.typeahead_group_${group}`);
  }
  return t("agent_chat.typeahead_label");
}
