import { Switch } from "@/components/ui/switch";
import { useT } from "@/i18n";

/**
 * Show the active pet's face as the app icon: the taskbar or Dock button, the
 * title bar and the tray (`[ui] pet_app_icon`, docs/pets.md "The app icon").
 */
export function AppIconControl({
  enabled,
  pending,
  onChange,
}: {
  enabled: boolean;
  pending: boolean;
  onChange: (enabled: boolean) => void;
}) {
  const t = useT();
  return (
    <section
      data-testid="pets-app-icon"
      className="mt-4 flex items-center gap-4 rounded-xl border border-border bg-card px-5 py-4"
    >
      <div className="min-w-0 flex-1">
        <p id="pets-app-icon-label" className="text-sm font-medium text-foreground-strong">{t("pets.app_icon.label")}</p>
        <p className="text-sm text-muted-foreground">{t("pets.app_icon.hint")}</p>
      </div>
      <Switch
        data-testid="pets-app-icon-switch"
        aria-labelledby="pets-app-icon-label"
        checked={enabled}
        disabled={pending}
        onCheckedChange={onChange}
      />
    </section>
  );
}
