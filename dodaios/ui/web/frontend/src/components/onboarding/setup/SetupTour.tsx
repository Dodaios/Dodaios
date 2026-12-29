import { useCallback, useRef, useState } from "react";
import type { useOnboarding } from "@/hooks/useOnboarding";
import { useLocaleChunk, useUiLanguage, type UiLanguage } from "@/i18n";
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
      onFinished({ restartRequired });
    },
    [preview, stepId, skipped, onb, onFinished, restartRequired],
  );

  if (!loadedOnceRef.current) return null;

  if (!isWizardStep(stepId)) {
    return <SectionWalk onDone={() => onFinished({ restartRequired })} />;
  }

  return (
    <SetupWizard
      step={stepId}
      preview={preview}
      restartRequired={restartRequired}
      onStep={(target) => goTo(target, skipped.filter((id) => id !== stepId))}
      onTakeTour={() => goTo("tour", skipped)}
      onComplete={finishSetup}
      onWakeRestartChange={setWakeRestartRequired}
    />
  );
}
