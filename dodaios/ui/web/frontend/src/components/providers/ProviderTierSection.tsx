/**
 * The provider-tier building blocks shared by every screen that lets a user
 * configure a provider: connection, test and state pieces.
 */

export type { ProviderTier } from "@/hooks/useProviders";
export { useTierHealth } from "./tier/tierShared";
export { ProviderCard } from "./tier/ProviderCard";
export { ProviderTestControl, ActiveControl, BaseUrlField, AuthWidget, CODEX_STATUS_KEY_BY_REASON } from "./tier/ProviderControls";
export { managedRuntimeBadge } from "./tier/LocalRuntimePanel";
export type { ManagedRuntimeBadge } from "./tier/LocalRuntimePanel";
export { OllamaRuntimePanel, LibraryBrowser, LocalModelDownloadPanel } from "./tier/OllamaPanels";
export { StateChip, Tag, PROVIDER_STATE_CHIPS, providerStateChip, StatusBadge } from "./tier/ProviderChips";
export type { ProviderStateChip } from "./tier/ProviderChips";
