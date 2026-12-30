import type { ReactNode } from "react";

import { PageHeader } from "@/components/layout/PageHeader";

export function ViewHeader({
  icon,
  title,
  titleBadge,
  subtitle,
  right,
}: {
  icon: ReactNode;
  title: string;
  titleBadge?: ReactNode;
  subtitle?: string;
  right?: ReactNode;
}) {
  // The one header every view wears (v4): `PageHeader` at the view gutter.
  // `titleBadge` rides in the actions slot, before the view's own controls.
  return (
    <div className="shrink-0 px-8">
      <PageHeader
        icon={icon}
        title={title}
        description={subtitle}
        className="pb-4"
        actions={
          titleBadge || right ? (
            <>
              {titleBadge}
              {right}
            </>
          ) : undefined
        }
      />
    </div>
  );
}
