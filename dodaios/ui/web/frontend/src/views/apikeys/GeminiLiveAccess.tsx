import { useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";
import { Segmented, SettingsGroup, SettingsRow } from "./settingsUi";

export function GeminiLiveAccess({ children }: { children: ReactNode }) {
  const t = useT();
  const [access, setAccess] = useState<"api" | "subscription">("api");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  async function openVoice() {
    setBusy(true);
    setMessage("");
    try {
      const response = await fetch("/api/live/google-account/voice", { method: "POST" });
      if (response.ok) setMessage(t("providers_page.google_voice_opened"));
      else {
        const reason = (await response.json()).detail;
        setMessage(t(reason === "google_account_required" || reason === "agy_required"
          ? "providers_page.google_voice_setup" : "providers_page.google_voice_unavailable"));
      }
    } catch {
      setMessage(t("providers_page.google_voice_unavailable"));
    } finally {
      setBusy(false);
    }
  }
  return (
    <SettingsGroup>
      <SettingsRow title={t("providers_page.access_title")} control={
        <Segmented size="xs" value={access} disabled={busy} onChange={setAccess}
          label={t("providers_page.access_title")} options={[
            { value: "subscription", label: t("providers_page.access_subscription") },
            { value: "api", label: t("providers_page.access_api_key") },
          ]} />
      } />
      {access === "api" ? children : (
        <SettingsRow title="Gemini Live" description={t("providers_page.google_voice_description")}
          control={<Button disabled={busy} onClick={() => void openVoice()}>{t("providers_page.google_voice_open")}</Button>}
          status={message ? <span role="status">{message}</span> : undefined} />
      )}
    </SettingsGroup>
  );
}

