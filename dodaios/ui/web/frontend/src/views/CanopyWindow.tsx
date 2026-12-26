import { useEffect } from "react";
import { useT } from "@/i18n";
import CanopyDialog from "./CanopyDialog";

/** A separate tool window with native title-bar controls and its own media surface. */
export default function CanopyWindow() {
  const t = useT();
  const title = t("sidebar.canopy.title");
  useEffect(() => {
    const previous = document.title;
    document.title = title;
    return () => { document.title = previous; };
  }, [title]);
  return <CanopyDialog detached onClose={() => window.close()} />;
}
