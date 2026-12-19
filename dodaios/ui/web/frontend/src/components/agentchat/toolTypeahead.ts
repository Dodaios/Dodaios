import { choiceTag } from "./composerChips";
import { browseToolRows } from "./browseToolRows";
import type { ToolChoice } from "./toolChoices";
import type { TypeaheadItem } from "./typeahead";

/**
 * Catalog rows (`/api/agent-chat/tools`) as `@` rows, in the Add menu's order
 * and with its rules: connectors, not the skills behind them, and nothing
 * disconnected until someone types a name.
 *
 * Kept separate from `typeahead.ts` so `marketplace/seed_catalog.json` (~71 KB)
 * loads on demand only when the assistant chat opens `@` mentions, never in
 * coding threads or `ThreadTimeline`.
 */
export function toolTypeaheadItems(rows: readonly ToolChoice[], query: string): TypeaheadItem[] {
  return browseToolRows([...rows], query).map((row) => ({
    value: choiceTag(row),
    label: row.label,
    hint: row.description,
    kind: "tool",
    group: `tool:${row.category}`,
    choice: row,
  }));
}
