import { useCallback, useRef, useState } from "react";
import type { useOnboarding } from "@/hooks/useOnboarding";
import { useLocaleChunk, useUiLanguage, type UiLanguage } from "@/i18n";
import { useAgentChatStore } from "@/store/agentChat";
import { useFirstSeatStore } from "@/store/firstSeat";
import { seatFirstChat, type FirstSeatPick } from "@/lib/firstSeat";
import { SectionWalk } from "./SectionWalk";
import { SetupWizard } from "./SetupWizard";
import { isWizardStep, resumeStep, type SetupStepId } from "./setupSteps";

type Onb = ReturnType<typeof useOnboarding>;

export interface SetupFinishOptions {
  /** True only when wake-word activation or UI language actually changed. */
  restartRequired: boolean;
}

/**
 * Streamlined first-run setup: opens directly on connecting/detecting coding
 * CLIs, with optional voice configuration and an optional 30-second tour.
 *
 * Fast-track completion ("Start coding" or "Skip for now") finishes directly
 * without forcing the tour or restarting the app unless a restart-requiring
 * setting (wake-word activation or UI language) changed.
 * `preview` (a replay from Settings) never writes onboarding state.
 */
export function SetupTour({
  onb,
  preview,
  onFinished,
  startAt,
}: {
  onb: Onb;
  preview: boolean;
  onFinished: (opts?: SetupFinishOptions) => void;
  startAt?: SetupStepId;
}) {
  const chunkReady = useLocaleChunk("onboarding");
  const loadedOnceRef = useRef(false);
  if (chunkReady) loadedOnceRef.current = true;
  const currentLang = useUiLanguage();
  const initialLangRef = useRef<UiLanguage>(currentLang);
  const [wakeRestartRequired, setWakeRestartRequired] = useState(false);

  // A replay starts from the beginning; a real first run resumes where it left off.
  const [stepId, setStepId] = useState<SetupStepId>(() =>
    preview ? (startAt ?? "connect") : resumeStep(onb.state?.current_step ?? null),
  );
  const [skipped, setSkipped] = useState<string[]>(() => onb.state?.skipped_steps ?? []);

  const restartRequired = currentLang !== initialLangRef.current || wakeRestartRequired;

  const pickRef = useRef<FirstSeatPick | null>(null);
  const onPick = useCallback((pick: FirstSeatPick) => {
    pickRef.current = pick;
  }, []);

  // The front page opened its chat before anything was connected. It moves to
  // a provider that answers here before the window closes and the person types.
  const finishing = useRef(false);
  const finish = useCallback(async () => {
    if (finishing.current) return;
    finishing.current = true;
    if (!preview) {
      try {
        if (await seatFirstChat(pickRef.current)) useAgentChatStore.getState().newChat();
        void useFirstSeatStore.getState().refresh();
      } catch (e) {
        // Setup still ends: the chat says itself when its provider cannot answer.
        console.warn("onboarding: the first chat keeps its provider", e);
      }
    }
    onFinished({ restartRequired });
  }, [preview, onFinished, restartRequired]);

  const goTo = useCallback(
    (target: SetupStepId, nextSkipped: string[]) => {
      setStepId(target);
      if (!preview) void onb.saveStep(target, nextSkipped);
    },
    [onb, preview],
  );

  const finishSetup = useCallback(
    (connected: boolean) => {
      if (!preview && !connected && stepId === "connect") {
        const nextSkipped = skipped.includes("connect") ? skipped : [...skipped, "connect"];
        setSkipped(nextSkipped);
        void onb.saveStep("connect", nextSkipped);
      }
      return finish();
    },
    [preview, stepId, skipped, onb, finish],
  );

  if (!loadedOnceRef.current) return null;

  if (!isWizardStep(stepId)) {
    return <SectionWalk onDone={() => void finish()} />;
  }

  return (
    <SetupWizard
      step={stepId}
      preview={preview}
      restartRequired={restartRequired}
      onStep={(target) => goTo(target, skipped.filter((id) => id !== stepId))}
      onTakeTour={() => goTo("tour", skipped)}
      onComplete={finishSetup}
      onPick={onPick}
      onWakeRestartChange={setWakeRestartRequired}
    />
  );
}
