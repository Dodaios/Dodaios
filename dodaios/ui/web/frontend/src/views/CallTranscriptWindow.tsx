import { useQuery } from "@tanstack/react-query";
import { useT } from "@/i18n";
import type { ConversationDetail } from "@/lib/chatsApi";

export default function CallTranscriptWindow({ callId }: { callId?: string }) {
  const t = useT();
  const id = callId ?? new URLSearchParams(window.location.search).get("call") ?? "";
  const detail = useQuery({
    queryKey: ["call-transcript", id],
    enabled: Boolean(id),
    queryFn: async ({ signal }): Promise<ConversationDetail> => {
      const response = await fetch(`/api/chats/voice/${encodeURIComponent(id)}`, { signal });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      return response.json();
    },
  });
  const messages = detail.data?.messages ?? [];
  return (
    <main data-testid="call-transcript-window" className="flex h-full min-h-0 flex-col bg-background text-foreground">
      <header className="border-b border-border px-6 py-4">
        <h1 className="mx-auto max-w-4xl text-lg font-semibold">{t("transcription.transcript")}</h1>
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto flex max-w-4xl flex-col gap-3 p-4 sm:p-6">
          {detail.isLoading ? <p role="status">{t("common.loading")}</p>
            : detail.isError || !id ? <div role="alert">{t("home.call.transcript_unavailable")}
                {id && <button className="ml-2 underline" onClick={() => void detail.refetch()}>{t("common.retry")}</button>}</div>
            : !messages.length ? <p>{t("home.call.no_words")}</p> : null}
          {messages.map((message, i) => {
            const user = message.role === "user";
            const subtitle = message.display_text?.trim() && message.display_text.trim() !== message.text.trim()
              ? message.display_text.trim()
              : null;
            return <p key={i} data-speaker={message.role}
              className={`w-fit max-w-[85%] whitespace-pre-wrap rounded-2xl px-4 py-2.5 text-sm leading-relaxed [overflow-wrap:anywhere] ${user
                ? "self-end rounded-br-md bg-blue-800 text-white" : "self-start rounded-bl-md bg-secondary text-foreground"}`}>
              <span className="sr-only">{user ? t("home.transcript_you") : t("sessions_view.assistant")} </span>{message.text}
              {subtitle && (
                <span
                  data-testid="transcript-subtitle"
                  lang={message.display_language || undefined}
                  className={`mt-1 block border-t pt-1 text-sm ${user ? "border-white/20 text-white/75" : "border-border/50 text-muted-foreground"}`}
                >
                  {subtitle}
                </span>
              )}
            </p>;
          })}
        </div>
      </div>
    </main>
  );
}
