import { useT } from "@/i18n";
import { THREAD_COLUMN_LIMITS, useIdeThreadsStore } from "@/store/ideThreads";
import { SettingsRow, SettingsSegmented } from "@/views/settings/SettingsLayout";

const OPTIONS = THREAD_COLUMN_LIMITS.map((limit) => ({ value: String(limit), label: String(limit) }));

/** How many threads may be open side by side; kept per computer, as it follows the screen. */
export function ThreadColumnsRow() {
  const t = useT();
  const maxColumns = useIdeThreadsStore((state) => state.maxColumns);
  const setMaxColumns = useIdeThreadsStore((state) => state.setMaxColumns);
  return (
    <SettingsRow
      title={t("settings_view.thread_columns.title")}
      description={t("settings_view.thread_columns.description")}
      control={
        <SettingsSegmented
          value={String(maxColumns)}
          onChange={(next) => setMaxColumns(Number(next))}
          ariaLabel={t("settings_view.thread_columns.title")}
          options={OPTIONS}
        />
      }
    />
  );
}
