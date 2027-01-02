import { fill } from "@/i18n";

/** The IDE always offers its own actions. Files and commands depend on the active runner. */
export function composerPlaceholder(triggers: readonly string[], t: (key: string) => string): string {
  const hints = [];
  if (triggers.includes("@")) hints.push(t("ide_threads.composer_hint_files"));
  if (triggers.includes("/") || triggers.includes("$")) hints.push(t("ide_threads.composer_hint_commands"));
  hints.push(t("ide_threads.composer_hint_actions"));
  return fill(t("ide_threads.composer_placeholder_hints"), { hints: hints.join(t("ide_threads.composer_hint_separator")) });
}
