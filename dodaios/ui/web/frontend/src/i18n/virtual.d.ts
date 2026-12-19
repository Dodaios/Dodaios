declare module "virtual:i18n-partition/*" {
  const dict: Record<string, unknown>;
  export default dict;
}

declare module "virtual:settings-search-index/initial" {
  import type {
    SettingsSearchIndex,
    SettingsSearchLanguage,
  } from "@/views/settings/settingsSearchKeys";
  const initialIndexes: Partial<Record<SettingsSearchLanguage, SettingsSearchIndex>>;
  export default initialIndexes;
}

declare module "virtual:settings-search-index/*" {
  import type { SettingsSearchIndex } from "@/views/settings/settingsSearchKeys";
  const index: SettingsSearchIndex;
  export default index;
}

declare module "virtual:quick-switch-labels" {
  const quickSwitchLocales: readonly Record<string, unknown>[];
  export default quickSwitchLocales;
}
