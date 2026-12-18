import { ArrowLeft, Trees } from "lucide-react";
import type { ReactNode } from "react";
import { OverlayModal } from "@/components/layout/OverlayModal";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";

export interface PlayerProps {
  onClose: () => void;
  detached?: boolean;
  switchMode?: ReactNode;
}

export function CanopyShell({ onClose, detached, actions, children }: PlayerProps & {
  actions: ReactNode;
  children: ReactNode;
}) {
  const t = useT();
  const title = t("sidebar.canopy.title");
  if (detached) {
    return (
      <main
        data-testid="canopy-window"
        data-own-wheel-zoom=""
        aria-label={title}
        className="fixed inset-0 flex min-h-0 flex-col overflow-hidden bg-background text-foreground"
      >
        <header className="flex h-11 shrink-0 items-center gap-2 border-b border-border bg-popover px-4">
          <Button type="button" size="sm" variant="ghost" onClick={onClose}
            aria-label={t("sidebar.canopy.back")} className="shrink-0">
            <ArrowLeft aria-hidden /><span className="hidden sm:inline">{t("sidebar.canopy.back")}</span>
          </Button>
          <Trees aria-hidden className="h-4 w-4 shrink-0 text-muted-foreground" />
          <h1 className="mr-auto truncate text-sm font-medium">{title}</h1>
          {actions}
        </header>
        {children}
      </main>
    );
  }
  return (
    <OverlayModal
      title={title}
      onClose={onClose}
      testId="canopy-dialog"
      openerSelector='[data-testid="sidebar-canopy"]'
      dataAttributes={{ "data-hides-native-browser": "", "data-own-wheel-zoom": "" }}
      className="h-full w-full sm:w-full"
      headerActions={actions}
    >
      {children}
    </OverlayModal>
  );
}
