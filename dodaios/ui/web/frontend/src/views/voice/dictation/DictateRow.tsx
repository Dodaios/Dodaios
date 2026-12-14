import { Loader2, Mic, Square } from "lucide-react";

import { ScrollingWaveform } from "@/components/agentchat/DictationButton";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import type { DictationStatus } from "@/hooks/useDictation";
import { useT } from "@/i18n";
import { cn } from "@/lib/utils";
import { formatCombo } from "@/views/settings/KeybindRow";
import { Group, Keycap, LoadingGroup, Row } from "@/views/voice/kit";

/**
 * How to dictate, as one row like every other row of the section.
 *
 * The label names the shortcut that is really configured, key by key. The
 * small round button at its end does the same thing as the shortcut: it starts
 * a dictation, and while one runs it stops it.
 *
 * A computer where dictation is not set up gets no row: the notice below it
 * says so and leads to the keys.
 */
export interface DictateRowProps {
  status: DictationStatus | null;
  loading: boolean;
  /** A start or stop request is on its way. */
  pending: "start" | "stop" | null;
  onToggle: () => void;
  /** The start and stop cue: `undefined` while the settings are not loaded. */
  sound?: boolean;
  /** The app-wide sound switch is off, so the cue is silent whatever `sound` says. */
  soundMuted?: boolean;
  onSoundChange?: (sound: boolean) => void;
}

export function DictateRow({
  status,
  loading,
  pending,
  onToggle,
  sound,
  soundMuted = false,
  onSoundChange,
}: DictateRowProps) {
  const t = useT();

  if (loading) return <LoadingGroup rows={1} testId="dictation-row-loading" />;
  if (!status?.available) return null;

  const accepting = pending === "start" && !status.active;
  const starting = status.capture_phase === "starting" || accepting;
  const finishing = status.capture_phase === "transcribing" || pending === "stop";
  const listening = status.active && !starting && !finishing;
  const buttonLabel = finishing
    ? t("chats_view.dictation_transcribing")
    : t(status.active ? "voiceui.dictation.stop" : "voiceui.dictation.start");

  return (
    <Group testId="dictation-row">
      <Row
        label={
          <span
            aria-live="polite"
            className="inline-flex items-center gap-row"
            data-testid="dictation-headline"
          >
            {finishing ? (
              t("chats_view.dictation_transcribing")
            ) : starting ? (
              t("chats_view.dictation_starting")
            ) : listening ? (
              t("voiceui.dictation.listening")
            ) : (
              <Instruction status={status} />
            )}
          </span>
        }
      >
        {listening && <ScrollingWaveform className="w-[min(20vw,12rem)] flex-none" />}
        <Button
          type="button"
          variant="secondary"
          size="icon"
          aria-label={buttonLabel}
          disabled={accepting || finishing}
          onClick={onToggle}
          className={cn("h-10 w-10 rounded-full", "[&>svg]:h-[18px] [&>svg]:w-[18px]")}
          data-testid="dictation-toggle"
        >
          {accepting || finishing ? (
            <Loader2 className="motion-safe:animate-spin" aria-hidden="true" />
          ) : status.active ? (
            <Square aria-hidden="true" />
          ) : (
            <Mic aria-hidden="true" />
          )}
        </Button>
      </Row>
      {sound !== undefined && onSoundChange && (
        <Row
          label={t("voiceui.dictation.sound")}
          below={
            soundMuted ? (
              <p className="pb-2 text-body text-muted-foreground" data-testid="dictation-sound-muted">
                {t("voiceui.dictation.sound_master_off")}
              </p>
            ) : undefined
          }
        >
          <Switch
            checked={sound}
            onCheckedChange={onSoundChange}
            aria-label={t("voiceui.dictation.sound")}
            data-testid="dictation-sound"
          />
        </Row>
      )}
    </Group>
  );
}

/**
 * "Hold [⌃] [⌥] to dictate", with every key of the shortcut on its own cap.
 *
 * The hold key comes first; a computer that only has the press-once key gets
 * that one named, and one with neither is told to use the button.
 */
function Instruction({ status }: { status: DictationStatus }) {
  const t = useT();
  const hold = status.hotkey ?? "";
  const press = status.hotkey_toggle ?? "";
  const combo = hold || press;
  if (!combo) return <>{t("voiceui.dictation.click")}</>;

  // The language owns the word order, so the sentence is cut at its key slot.
  const template = t(hold ? "voiceui.dictation.hold" : "voiceui.dictation.press");
  const [before, after = ""] = template.split("{keys}");
  const keys = formatCombo(combo).split(" + ").filter(Boolean);

  return (
    <>
      {before.trim() && <span>{before}</span>}
      {keys.map((key, index) => (
        <Keycap key={`${key}-${index}`}>{key}</Keycap>
      ))}
      {after.trim() && <span>{after}</span>}
    </>
  );
}
