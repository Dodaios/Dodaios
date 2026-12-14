import { useEffect, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { WSClient } from "@/lib/ws";
import { isAutopilotToastsEnabled } from "@/lib/autopilotToasts";
import {
  deliverDictationText,
  documentOwnsDictation,
  isForThisWindow,
} from "@/lib/dictationTarget";
import { clearVoiceInputLevel, setVoiceInputLevel } from "@/lib/voiceInputLevel";
import { clearDictationLevel, setDictationLevel } from "@/lib/dictationLevel";
import { clearVoiceOutputLevel, setVoiceOutputLevel } from "@/lib/voiceOutputLevel";
import {
  SECTION_LABEL_KEYS,
  VOICE_STATES,
  resolveSectionId,
  useEventStore,
  type ChatMessage,
  type VoiceState,
} from "@/store/events";
import { useSubAgentStore, SUB_AGENT_EVENT_NAMES } from "@/store/dodaiosAgents";
import {
  useCommandActivityStore,
  COMMAND_ACTIVITY_EVENTS,
} from "@/store/commandActivity";
import { isDictationStartFailure } from "@/lib/dictationRefusal";
import { STT_FAILURE_REASONS } from "@/hooks/useDictation";
import { useMicrophoneToast } from "@/hooks/useMicrophoneToast";
import { usePermissionToast } from "@/hooks/usePermissionToast";
import { handleAppshotEditRequest } from "@/store/appshotEditor";
import { useDesignsStore } from "@/store/designs";
import { MEMORY_WRITE_EVENT, useMemoryWrites } from "@/store/memoryWrites";
import { useHomeStore } from "@/store/home";
import { useAgentChatStore } from "@/store/agentChat";
import { invalidateAgentChatSessions } from "@/lib/agentChatApi";
import { openCodingThread } from "@/components/agentic/threads/openCodingThread";
import { PANE_ACTIVITY_EVENT } from "@/store/workspacePanes";
import { WSEventEnvelope, WSWelcome } from "@/schema/ws";
import {
  useI18nStore,
  hydrateUiLanguage,
  hydrateReplyLanguage,
  hydrateSttLanguage,
  normalizeUiLanguage,
  translate,
  fill,
} from "@/i18n";
import { backendMessage } from "@/lib/backendMessage";
import { hydrateUiTheme } from "@/hooks/useTheme";
import { announceDictationSettings } from "@/hooks/usePromptMode";
import { petKeys } from "@/hooks/usePets";
import { focusChatComposer, startNewTextChat } from "@/lib/newChat";
import { SPEAKER_MUTE_EVENT } from "@/lib/speakerMute";
import { onAgentAttention, seedAgentAttention } from "@/components/society/attention/attentionBus";
import { onNotificationOpened } from "@/lib/notifyOpen";

let singleton: WSClient | null = null;

export function getWSClient(): WSClient | null {
  return singleton;
}

/**
 * Mount-point for the WS connection. Updates the Zustand store as events arrive.
 * Designed to be called once from <App />; subsequent calls short-circuit.
 *
 * Event normalization: server sends envelope field `event_name`, `timestamp_ns`,
 * `source_layer`; we map those to the UI store's `name`, `ts`, `layer` fields.
 * Voice-state changes ride on `SystemStateChanged` with `payload.new_state` in
 * all-caps — we lowercase it to match the VoiceState enum.
 */
export function useWebSocket(): void {
  const mounted = useRef(false);
  const queryClient = useQueryClient();
  const setConnected = useEventStore((s) => s.setConnected);
  const setWarming = useEventStore((s) => s.setWarming);
  const pushEvent = useEventStore((s) => s.pushEvent);
  const setVoice = useEventStore((s) => s.setVoice);
  const setVoiceReady = useEventStore((s) => s.setVoiceReady);
  const setTranscription = useEventStore((s) => s.setTranscription);
  const pushMessage = useEventStore((s) => s.pushMessage);
  const setChatThinking = useEventStore((s) => s.setChatThinking);
  const setActiveSection = useEventStore((s) => s.setActiveSection);
  const setBrainProvider = useEventStore((s) => s.setBrainProvider);
  const pushToast = useEventStore((s) => s.pushToast);
  const { onEvent: onPermissionEvent, seed: seedPermissionToast } = usePermissionToast();
  const onMicrophoneEvent = useMicrophoneToast();

  useEffect(() => {
    if (mounted.current) return;
    mounted.current = true;

    let legacyDictation = false;
    const client = new WSClient({
      // `connected` is welcome-gated (see the welcome branch below), so a raw
      // socket open must NOT mark connected — the fast-boot bootstrap also
      // opens then closes with 1013 without ever sending a welcome frame.
      onOpen: () => {},
      onClose: (code, info) => {
        legacyDictation = false;
        // 1013 = bootstrap "try again later" → backend still warming, not down.
        // A 4401 with a successful ticket mint (WebKit cookie-less handshake,
        // BUG-065) is equally transient: the next attempt already carries a
        // fresh credential, so keep the "starting" state instead of flashing
        // OFFLINE. A 4401 whose mint failed means the session is dead — that
        // one falls through to the honest offline state.
        setWarming(code === 1013 || Boolean(info?.authRetryPending));
        setConnected(false);
        // The events that end a dictation travel on this socket. Without it
        // a composer would wait for a text that cannot arrive any more.
        failOpenDictation();
        clearVoiceInputLevel("native");
        clearVoiceOutputLevel("native");
      },
      onMessage: (raw) => {
        if (!raw || typeof raw !== "object") return;
        const frame = raw as {
          type?: unknown;
          input?: unknown;
          output?: unknown;
          event_name?: unknown;
        };

        // Fast-path 30 Hz audio level frames: zero allocations and zero
        // validator overhead. Skip redundant writes when already silent.
        if (frame.type === "audio.level") {
          const input = frame.input;
          if (typeof input === "number" && Number.isFinite(input) && input >= 0 && input <= 1) {
            const output = frame.output;
            if (
              output !== undefined &&
              (typeof output !== "number" || !Number.isFinite(output) || output < 0 || output > 1)
            ) return;
            // A settings view can rejoin an existing recording after reconnect.
            setDictationLevel(input);
            // Older desktops lack the first-frame event. Only an actual input
            // sample (or a transcript below) can confirm capture on those hosts.
            if (legacyDictation && input > 0 && useEventStore.getState().dictationCapture === "starting") {
              useEventStore.setState({ dictationCapture: "recording" });
            }
            setVoiceInputLevel(input, "native");
            if (output !== undefined) setVoiceOutputLevel(output, "native");
          }
          return;
        }

        // Fast-path bundle hot-reload push event (avoids polling GET / every 5s).
        if (frame.type === "bundle_changed") {
          window.dispatchEvent(new CustomEvent("dodaios:bundle-changed", { detail: raw }));
          return;
        }

        if (frame.type === "welcome") {
          const welcome = WSWelcome.safeParse(raw);
          if (!welcome.success) return;
          // The real app sends `welcome` immediately after accepting the socket;
          // this — not the raw open — is the authoritative "connected" signal.
          setConnected(true);
          setWarming(false);
          // A new connection does not replay what the last one missed, so a
          // dictation still open here has lost its ending.
          failOpenDictation();
          // Re-seed voiceReady on EVERY (re)connect. VoiceBootStatus is a
          // one-shot bus event, so a socket that (re)connects after readiness
          // already flipped — e.g. the fast-boot 1013 reconnect — or whose
          // one-time mount-seed (useVoiceStatus) failed would otherwise keep a
          // stale value and leave the banner stuck on "starting up". This makes
          // the REST mirror the authoritative source on each connect.
          void fetch("/api/voice/status")
            .then((r) => (r.ok ? r.json() : null))
            .then((data) => {
              if (data && typeof data.ready === "boolean") setVoiceReady(data.ready);
            })
            .catch(() => {
              // Offline / headless: keep the current value; the live
              // VoiceBootStatus event still updates it if/when it arrives.
            });
          // Re-seed the assistant name on EVERY (re)connect for the same
          // reason: under autostart the mount-seed fetch can race a backend
          // that is not serving yet, leaving the neutral "Assistant" brand
          // stuck on every surface until a reload. The welcome frame is the
          // authoritative "backend is up" signal — useAssistantNameSeed
          // listens for this event and re-fetches the resolved name.
          window.dispatchEvent(new CustomEvent("jarvis:assistant-name-changed"));
          // Re-seed the permission toast on EVERY (re)connect too: a
          // PermissionNeeded published while no window was connected (autostart
          // with the window hidden, a wake-word denial before the socket opened)
          // is a one-shot bus event and would otherwise never be told.
          seedPermissionToast();
          // The "waiting for you" badge, re-read on every (re)connect.
          seedAgentAttention();
          return;
        }

        if (frame.type !== "event") return;

        const parsed = WSEventEnvelope.safeParse(raw);
        if (!parsed.success) return;
        const env = parsed.data;

        if (env.event_name === "BundleChanged" || env.event_name === "bundle_changed") {
          window.dispatchEvent(new CustomEvent("dodaios:bundle-changed", { detail: env.payload }));
        }

        const tsMs = Math.floor(env.timestamp_ns / 1_000_000);

        pushEvent({
          id: `${env.timestamp_ns}-${env.trace_id.slice(0, 8)}`,
          name: env.event_name,
          layer: env.source_layer,
          // Backend sends wall-clock nanoseconds (time.time_ns()); JS Date wants
          // milliseconds. Without this divide new Date(ts) is "Invalid Date".
          ts: tsMs,
          trace_id: env.trace_id,
          payload: env.payload,
        });

        // Every screen look is an appshot to the user: the desktop overlay
        // flashes at the shutter, and this one line is the in-app receipt.
        if (env.event_name === "AppshotTaken") {
          const payload = env.payload as { delivered_to?: unknown; target_label?: unknown };
          const label = typeof payload.target_label === "string" ? payload.target_label : "";
          if (payload.delivered_to === "refused") {
            pushToast("warning", translate("appshots.toast_refused").replace("{0}", label));
          } else {
            pushToast("success", translate("appshots.try_done"));
          }
        }

        // A click on the appshot card in the screen corner: the editor opens
        // over whatever is on screen (AppshotEditorHost) — no navigation.
        if (env.event_name === "AppshotEditRequested") {
          const outcome = handleAppshotEditRequest(env.payload, { solo: useEventStore.getState().solo });
          if (outcome === "gone") pushToast("warning", translate("appshots.editor.gone"));
        }

        // Live reasoning trace: while the text chat is waiting on a reply,
        // turn-progress events (tools, computer-use, worker dispatch, ...)
        // become visible thinking steps. Gated on chatThinking inside the
        // store, so this is a cheap no-op for every other event.
        useEventStore
          .getState()
          .ingestThinkingEvent(env.event_name, env.payload, tsMs);

        // Live shell-command activity: the ToolExecutor's run_shell events
        // become lines on the deck's Terminals card. Pre-filtered on the
        // three action event names; the store ignores every other tool.
        if (COMMAND_ACTIVITY_EVENTS.has(env.event_name)) {
          useCommandActivityStore
            .getState()
            .ingest(env.event_name, env.trace_id, env.payload, tsMs);
        }

        // A feature a macOS permission stopped: ONE toast with one button, only
        // in the owner window and only when the person started the feature
        // (lib/permissionToast). It reads just these two events.
        if (env.event_name === "PermissionNeeded" || env.event_name === "PermissionResolved") {
          onPermissionEvent(env.event_name, env.payload);
        }

        // The microphone is allowed and still cannot be heard: the audio system
        // stopped answering for it, or it delivers no sound at all. ONE toast
        // that names the input and offers the way out (lib/microphoneToast).
        if (env.event_name === "MicrophoneTrouble" || env.event_name === "MicrophoneRecovered") {
          onMicrophoneEvent(env.event_name, env.payload);
        }

        if (env.event_name === "DictationStarted") {
          legacyDictation = (env.payload as { capture_pending?: boolean }).capture_pending !== true;
          clearDictationLevel();
          useEventStore.setState({ dictationCapture: "starting" });
        }
        if (env.event_name === "DictationCaptureReady") {
          clearDictationLevel();
          useEventStore.setState({ dictationCapture: "recording" });
        }

        // A dictation that could not start, or one the backend gave up on.
        // The composer shows its recording pill from the moment the person
        // presses the mic, so without this the pill stays with a waveform.
        // Only a window with a dictation of its own reacts.
        if (
          (env.event_name === "DictationRefused" &&
            isDictationStartFailure((env.payload as { reason?: unknown }).reason)) ||
          (env.event_name === "ErrorOccurred" &&
            (env.payload as { layer?: unknown }).layer === "ui.web.dictation")
        ) {
          failOpenDictation();
        }

        // The microphone closed and the recording is being transcribed. The
        // composer's own Stop already said so; this covers a recording that
        // ended another way (the length limit, the keyboard shortcut).
        if (env.event_name === "DictationTranscribing") {
          clearDictationLevel();
          useEventStore.setState({ dictationCapture: "transcribing" });
          clearVoiceInputLevel("native");
          useEventStore.getState().markDictationTranscribing();
        }

        if (env.event_name === "DictationTranscript") {
          routeDictationTranscript(env.payload as DictationTranscriptPayload);
        }

        // Always the last event of a dictation. A composer still waiting at
        // this point got no text, and the outcome says why.
        if (env.event_name === "DictationCompleted") {
          legacyDictation = false;
          clearDictationLevel();
          useEventStore.setState({ dictationCapture: "idle" });
          clearVoiceInputLevel("native");
          const store = useEventStore.getState();
          if (store.dictationPhase !== "idle") {
            const { outcome, error } = env.payload as { outcome?: unknown; error?: unknown };
            const ended =
              outcome === "empty" ? "empty" : outcome === "cancelled" ? "cancelled" : "failed";
            store.finishDictation("", ended);
            // The pill is gone and the box is unchanged; without a word the
            // person cannot tell a muted microphone from a refused key.
            if (ended === "empty") {
              store.pushToast("info", translate("chats_view.dictation_nothing_heard"));
            } else if (ended === "failed") {
              store.pushToast("error", translate(dictationFailureKey(error)));
            }
          }
        }

        // Front page: the live transcript (heard words, spoken answers,
        // typed turns) the voice stage shows. Same shape of call; the
        // reducer ignores everything but the four text events.
        useHomeStore
          .getState()
          .ingest(env.event_name, env.payload, tsMs);

        // Jarvis-Agents dashboard: build the live tree from the Phase-5.5 events.
        if (SUB_AGENT_EVENT_NAMES.has(env.event_name)) {
          useSubAgentStore
            .getState()
            .ingestEvent(env.event_name, env.trace_id, env.timestamp_ns, env.payload);
        }

        if (env.event_name === "SystemStateChanged") {
          const p = env.payload as { new_state?: unknown; previous?: unknown };
          const state = p.new_state;
          if (typeof state === "string") {
            const lower = state.toLowerCase();
            if (isVoiceState(lower)) setVoice(lower);
            // A state boundary invalidates the previous phase's sample. Native
            // capture will immediately supply a fresh value while listening.
            clearVoiceInputLevel("native");
            clearVoiceOutputLevel("native");
            // The live-transcript box has no other reset path: without this,
            // the last utterance of a session survives into READY/IDLE and the
            // next session, masquerading as a frozen live transcript (live
            // incidents 2026-07-15/16: a stale "Was" sat in the sidebar long
            // after its session ended). Clear at every session boundary —
            // entering IDLE (session over) and leaving IDLE (fresh session).
            const previous =
              typeof p.previous === "string" ? p.previous.toLowerCase() : "";
            if (lower === "idle" || previous === "idle") {
              setTranscription("", true);
            }
          }
        }

        // The voice feature warms up ~20s after the window connects; the
        // backend announces readiness over this envelope. Drives the sidebar
        // "Voice starting…" indicator. payload: { ready: boolean, detail: string }.
        if (env.event_name === "VoiceBootStatus") {
          const ready = (env.payload as { ready?: unknown }).ready;
          if (typeof ready === "boolean") setVoiceReady(ready);
        }

        if (env.event_name === "MessageSent") {
          const p = env.payload as {
            role?: string;
            text?: string;
            thread_id?: string;
            source_layer?: string;
          };
          if (
            p.role &&
            p.text &&
            (p.role === "user" ||
              p.role === "assistant" ||
              p.role === "system" ||
              p.role === "preamble")
          ) {
            const msg: ChatMessage = {
              id: `${env.timestamp_ns}-${env.trace_id.slice(0, 8)}`,
              role: p.role,
              content: p.text,
              // ns → ms (see EventItem mapping above).
              ts: tsMs,
              thread_id: p.thread_id,
            };
            pushMessage(msg);
            // Brain reply (or system diagnostic) has arrived — thinking off.
            // The "preamble" role is the Flash-Brain pre-ack; it does NOT end
            // the thinking state because the assistant's main reply is still
            // pending. Only "assistant" / "system" clear the indicator.
            if (p.role === "assistant") {
              // Snapshot the live reasoning trace onto this reply so the
              // "Thought for Xs" disclosure can replay it. Also clears the flag.
              useEventStore.getState().finishThinking(msg.id);
            } else if (p.role === "system") {
              setChatThinking(false);
            }
          }
        }

        if (env.event_name === "ErrorOccurred") {
          // Brain errors abort the wait cycle, otherwise the indicator hangs
          // until the 60s timeout. We ignore other layer errors here.
          const p = env.payload as {
            layer?: string;
            source_layer?: string;
            message?: string;
            recoverable?: boolean;
          };
          if (p.layer === "brain" || p.source_layer === "brain") {
            setChatThinking(false);
          }
          // A realtime provider failed or crossed families mid-call. This is
          // the ONLY channel that reaches the desktop surface, where the
          // provider_warning / provider_fallback control frames never leave
          // the pipeline — so without it a call that silently moved to another
          // provider (and another billing path, AP-22) said nothing at all.
          const layer = p.layer ?? p.source_layer ?? "";
          if (layer.startsWith("realtime.")) {
            const detail = typeof p.message === "string" ? p.message.trim() : "";
            pushToast(
              p.recoverable === false ? "error" : "warning",
              detail || translate("use_web_socket.realtime_provider_issue"),
            );
            // The live provider/model may have changed with it.
            void queryClient.invalidateQueries({ queryKey: ["voice-mode"] });
          }
        }

        // A society agent's derived place changed (trusted rules in the
        // backend): the island re-reads its roster so the figure walks now,
        // not on the next 30 s poll.
        if (env.event_name === "SocietyCheckpointChanged") {
          void queryClient.invalidateQueries({ queryKey: ["society", "roster"] });
        }

        // A build in the self-building ledger opened or moved: "Built for
        // you", its nav count and the "built by" badges re-read the ledger.
        // Never a toast — the loop does not interrupt (docs/self-build.md).
        if (env.event_name === "SelfBuildChanged") {
          void queryClient.invalidateQueries({ queryKey: ["self-build"] });
          void queryClient.invalidateQueries({ queryKey: ["learning-book"] });
        }

        // A learned change was recorded or moved (on trial, kept, taken back):
        // the Self-improvement page re-reads what is in effect. Never a toast —
        // the nights are quiet (docs/self-improvement.md).
        if (env.event_name === "SelfChangeChanged") {
          void queryClient.invalidateQueries({ queryKey: ["self-improvement"] });
          void queryClient.invalidateQueries({ queryKey: ["learning-book"] });
        }

        // A proposal, a run or a project of the build loop moved: Folio reads
        // its page again. Never a toast: the loop does not interrupt.
        if (env.event_name === "FolioChanged") {
          void queryClient.invalidateQueries({ queryKey: ["folio"] });
          void queryClient.invalidateQueries({ queryKey: ["learning-book"] });
        }

        // A node was created or revised: the open page or editor follows now,
        // and an agent's work plays back live (docs/node-live-build.md).
        // Its code (and the live store) is fetched on the first one, so the
        // app's start stays light: the name is `NODE_CHANGED_EVENT` there.
        if (env.event_name === "NodeChanged") {
          const payload = env.payload;
          void import("@/components/nodes/live/receive").then((live) => live.receiveNodeChange(payload, queryClient));
        }

        // The bar owns a separate window. Opening it must leave the main
        // workspace and any draft on stage untouched.
        if (env.event_name === "ComposeRequested" && env.payload.source !== "jarvis_bar" && !useEventStore.getState().solo) {
          startNewTextChat();
          focusChatComposer();
        }

        // The assistant's voice was muted or unmuted somewhere else (the
        // pet's speaker disc, another window); in-app speaker toggles follow.
        if (env.event_name === "VoiceSpeakerMuteChanged") {
          const p = env.payload as { muted?: unknown; revision?: number };
          if (typeof p.muted === "boolean") {
            window.dispatchEvent(
              new CustomEvent(SPEAKER_MUTE_EVENT, { detail: {
                muted: p.muted, ...(typeof p.revision === "number" ? { revision: p.revision } : {}),
              } }),
            );
          }
        }

        // The active pet, its look or its visibility changed (this window,
        // another one, the shortcut): the My Pets page re-reads the list.
        if (env.event_name === "PetChanged") {
          void queryClient.invalidateQueries({ queryKey: petKeys.all });
        }

        // An agent's memory file is being written, or the write settled: the
        // lead pet's thought bubble names the file (store/memoryWrites).
        if (env.event_name === MEMORY_WRITE_EVENT) {
          useMemoryWrites.getState().receive(env.payload);
        }

        if (env.event_name === "TranscriptionUpdate") {
          const p = env.payload as { text?: string; is_final?: boolean };
          if (typeof p.text === "string") {
            setTranscription(p.text, Boolean(p.is_final));
          }
        }

        // The typed chat's reply as it is written: cumulative snapshots
        // from the chat bridge, shown muted under the live steps until the
        // final MessageSent replaces them. Voice channels feed the home
        // store's lane through `ingest` above.
        if (env.event_name === "AssistantTextDelta") {
          const p = env.payload as {
            text?: string;
            thread_id?: string;
            channel?: string;
            done?: boolean;
          };
          if (p.channel === "chat" && typeof p.text === "string") {
            useEventStore.getState().setLiveReply({
              text: p.text,
              threadId: p.thread_id ?? "",
              done: Boolean(p.done),
              ts: tsMs,
            });
          }
        }

        if (env.event_name === "NavigateSidebar") {
          const p = env.payload as { section?: string; target?: string; target_id?: string };
          const solo = useEventStore.getState().solo;
          // A retired id ("outputs") still arrives from older deep links and
          // spoken aliases; it lands on the section that holds its content now.
          const section = resolveSectionId(p.section);
          if (section !== null) {
            if (section === "visualization") {
              // The one section whose event can mean "and here is a NEW
              // picture": the visualize tool publishes this right after
              // archiving one. Landing on the gallery with the newest tile
              // merely selected would make the user hunt for what they just
              // asked to see, so stage it. `requestVisual` does both halves in
              // one update, and is the safe call in a solo window too — there
              // it stages without switching the section, which is precisely
              // what a detached Visualization window needs.
              useEventStore.getState().requestVisual();
            } else if (!solo) {
              // A detached solo window is pinned to its one section; the spoken
              // "go to settings" targets the main window, and following it here
              // would blank the very view the user split off to keep.
              setActiveSection(section);
              // One thing inside the section: an agent's chat or a conversation.
              if (section === "chats" && p.target_id) {
                if (p.target === "agent") {
                  useHomeStore.getState().openAgentChat(p.target_id);
                } else if (p.target === "chat") {
                  const events = useEventStore.getState();
                  events.setActiveConversation("text", null);
                  events.setMessages([]);
                  useHomeStore.getState().openAgentChat(null);
                  useAgentChatStore.getState().openSession(p.target_id);
                  useHomeStore.getState().setJarvisCardMode("chat");
                }
              }
              // A coding agent Dodaios opened on a spoken request: the IDE
              // comes forward in Chat on that thread, whichever layout it
              // was left in.
              if (section === "agentic-ide" && p.target === "thread" && p.target_id) {
                invalidateAgentChatSessions();
                openCodingThread(p.target_id);
              }
            }
            // The Settings "Autopilot Toasts" switch owns this note.
            if (!solo && isAutopilotToastsEnabled()) {
              pushToast(
                "info",
                `${translate("use_web_socket.jarvis_opened")} ${translate(SECTION_LABEL_KEYS[section])}`,
              );
            }
          }
        }

        if (env.event_name === "BrainProviderSwitched") {
          const p = env.payload as { to_provider?: string; from_provider?: string };
          if (typeof p.to_provider === "string") {
            setBrainProvider(p.to_provider);
            pushToast("success", fill(translate("provider_switcher.switched_toast"), { provider: p.to_provider }));
            // The switch payload carries no model, so re-fetch the authoritative
            // status (provider + model) — keeps the sidebar model line fresh
            // after a voice/UI provider switch. useBrainStatus listens for this.
            window.dispatchEvent(new CustomEvent("jarvis:brain-switched"));
          }
        }

        if (env.event_name === "SecretConfigured") {
          // Trigger only — ApiKeysView refreshes its own provider list.
          window.dispatchEvent(new CustomEvent("jarvis:secret-configured", { detail: env.payload }));
        }

        if (env.event_name === "ProviderHealthChanged") {
          // Trigger only — a real call just changed a provider's recorded
          // health. The status dots (tabs, sidebar, dock, chat picker) re-read
          // with a plain GET; nothing here or there probes a provider.
          window.dispatchEvent(
            new CustomEvent("jarvis:provider-health-changed", { detail: env.payload }),
          );
        }

        if (env.event_name === "DictationPromptModeChanged") {
          // The switch flipped somewhere this window did not click — the
          // native Jarvis bar's sparkle, another window — and every pill and
          // card mirrors the one authoritative value.
          const p = env.payload as { enabled?: unknown };
          if (typeof p.enabled === "boolean") {
            announceDictationSettings({ prompt_mode: p.enabled });
          }
        }

        if (env.event_name === "ContactChanged") {
          // Trigger only — ContactsView re-fetches its own list, so a contact
          // saved by voice (contact-upsert) appears without a manual refresh.
          // payload: { action: created|updated|deleted, slug, name }.
          window.dispatchEvent(
            new CustomEvent("jarvis:contact-changed", { detail: env.payload }),
          );
        }

        if (
          env.event_name === "AgenticIdeTerminalsAdded" ||
          env.event_name === "AgenticIdeTerminalsClosed" ||
          // A whole workspace opened, was restored after a restart, came to the
          // front, or closed. Same treatment as a pane change and for a
          // stronger reason: a view holding a workspace that no longer exists
          // has panes that connect to nothing, so it does not merely look
          // stale — it stops working, and until this event existed nothing but
          // a reload told it (2026-07-28).
          env.event_name === "AgenticIdeWorkspaceChanged"
        ) {
          // Panes were changed by voice or the CLI. The workspace view loads its
          // state once on mount, so without this it would keep showing the old
          // grid while the agents are already running. Trigger only — the view
          // re-runs its own fetch, which is the single source of truth for the
          // layout.
          window.dispatchEvent(
            new CustomEvent("jarvis:agentic-ide-changed", { detail: env.payload }),
          );
        }

        if (env.event_name === "AgenticIdePromptSent") {
          // Jarvis typed an instruction into a pane. The pane will show it as
          // the agent echoes it back, but that is one path and the user is
          // usually not looking at it while speaking — so the fact is stated
          // here too, on the socket every screen already holds.
          const p = env.payload as {
            terminal?: string;
            submitted?: boolean | null;
          };
          if (typeof p.terminal === "string" && p.terminal.length > 0) {
            // Three states, exactly as the backend reports them (see
            // `terminal_prompt` in agentic_ide_routes.py): true — the agent
            // took it; false — the text is provably still in its input box;
            // null — the pane never visibly showed it arriving and no claim
            // can be made either way. Null used to be read as false and told
            // the user "not sent" about a prompt the agent was already
            // answering (T11, 2026-08-27); it has its own, milder line now.
            const submitted = p.submitted === true;
            const unconfirmed = p.submitted !== true && p.submitted !== false;
            pushToast(
              submitted ? "success" : unconfirmed ? "info" : "warning",
              submitted
                ? `${translate("use_web_socket.prompt_sent")} ${p.terminal}`
                : `${p.terminal}: ${translate(
                    unconfirmed
                      ? "use_web_socket.prompt_unconfirmed"
                      : "use_web_socket.prompt_not_submitted",
                  )}`,
            );
            window.dispatchEvent(
              new CustomEvent("jarvis:agentic-ide-prompt", { detail: p }),
            );
          }
        }

        if (env.event_name === "AgenticIdePaneActivity") {
          // One pane's agent changed state — started, stopped, asked, died.
          // The payload is the activity half of a `/panes` row, so the session
          // list and the grid patch their row in place the moment the sweep
          // decides, instead of showing a spinner over a finished session
          // until their next poll (up to four seconds in the sidebar). No
          // toast: the bell is the surface for "it finished", this is the
          // badge keeping up with the pane.
          window.dispatchEvent(
            new CustomEvent(PANE_ACTIVITY_EVENT, { detail: env.payload }),
          );
        }

        if (env.event_name === "AgenticIdeComposeProgress") {
          // One beat of a brief being written for a pane — the prompt bar
          // shows it as a live status line. Deliberately no toast: a single
          // composition emits several beats, and toasting each would bury the
          // warnings that matter.
          window.dispatchEvent(
            new CustomEvent("jarvis:agentic-ide-compose", { detail: env.payload }),
          );
        }

        if (env.event_name === "AgenticIdeCodingModeChanged") {
          // Coding mode changes how Jarvis answers on EVERY screen, so the
          // app-wide indicator has to hear about a switch made anywhere — by
          // voice, by the CLI, or in a workspace view the user is not looking
          // at. Trigger only; useCodingMode re-reads the authoritative state.
          window.dispatchEvent(
            new CustomEvent("jarvis:agentic-ide-mode", { detail: env.payload }),
          );
        }

        // Live interface-language switch (voice / Control API / another client):
        // the whole app re-renders in the new language with no reload. push:false
        // so receiving the broadcast does not echo a PUT back.
        if (env.event_name === "UiLanguageChanged") {
          const p = env.payload as { language?: string };
          const norm = normalizeUiLanguage(p.language);
          if (norm) {
            useI18nStore.getState().setUi(norm, { push: false });
          }
        }

        // A design was made, changed, deleted or switched (Dodaios in a chat,
        // Settings in another window): reload the list and repaint.
        if (env.event_name === "UiDesignChanged") {
          void useDesignsStore.getState().load();
        }

        // Live theme switch (Control API / another client). ThemeProvider owns
        // the repaint; this only relays the value, so the provider stays the one
        // place that writes the class on <html>.
        if (env.event_name === "UiThemeChanged") {
          const p = env.payload as { theme?: string };
          if (p.theme === "dark" || p.theme === "light" || p.theme === "system") {
            window.dispatchEvent(
              new CustomEvent("jarvis:theme-changed", { detail: { theme: p.theme } }),
            );
          }
        }

        // A voice command / the Control API writes config via the atomic writer,
        // which fires ConfigReloaded (not UiLanguageChanged). Re-hydrate the
        // affected language setting so the UI reflects it live.
        if (env.event_name === "ConfigReloaded") {
          const p = env.payload as { changed_keys?: unknown };
          const keys = Array.isArray(p.changed_keys) ? (p.changed_keys as string[]) : [];
          if (keys.includes("ui.language")) void hydrateUiLanguage();
          if (keys.includes("brain.reply_language")) void hydrateReplyLanguage();
          if (keys.includes("stt.language")) void hydrateSttLanguage();
          if (keys.includes("ui.theme")) void hydrateUiTheme();
          // Relayed for cards that own a config value nothing else tracks (the
          // per-provider realtime model/voice pins). Each listener filters the
          // keys it cares about, so this stays one cheap fan-out.
          window.dispatchEvent(
            new CustomEvent("jarvis:config-reloaded", {
              detail: { changed_keys: keys },
            }),
          );
        }

        if (env.event_name === "AgentAttentionChanged") onAgentAttention(env.payload, queryClient);
        // A clicked desktop notification: open the conversation at that message.
        if (env.event_name === "NotificationOpened") onNotificationOpened(env.payload);

        if (env.event_name === "ToastNotification") {
          const p = env.payload as { kind?: string; message?: string };
          if (typeof p.message === "string") {
            const kind = p.kind === "error" || p.kind === "warning" || p.kind === "success"
              ? p.kind
              : "info";
            pushToast(kind, p.message);
          }
        }

        if (env.event_name === "DocIndexReloaded") {
          // The registry can reload while the reader is not mounted. Invalidate
          // the complete docs cache here so navigation, details, and search all
          // reflect the same index the next time they are shown.
          void queryClient.invalidateQueries({ queryKey: ["docs"] });
        }

        if (env.event_name === "MarketplaceItemInstalled") {
          void queryClient.invalidateQueries({ queryKey: ["society", "capabilities"] });
          // The install may have come from anywhere: a terminal running
          // `jarvis marketplace install`, a spoken sentence, the storefront's
          // button, or another window of this app. Only the window that
          // pressed a button knows to refresh itself — every other one used to
          // keep showing a library the file was already in until it was
          // restarted. Reload the lane that changed, wherever it came from.
          const p = env.payload as { kind?: string };
          void queryClient.invalidateQueries({ queryKey: ["marketplace-community"] });
          if (p.kind === "skill") {
            void queryClient.invalidateQueries({ queryKey: ["skills"] });
          } else if (p.kind === "plugin") {
            void queryClient.invalidateQueries({ queryKey: ["marketplace-plugins"] });
          } else if (p.kind === "agent") {
            void queryClient.invalidateQueries({ queryKey: ["society", "roster"] });
          }
        }

        if (env.event_name === "SkillRegistryReloaded" || env.event_name === "BrainToolsChanged") {
          void queryClient.invalidateQueries({ queryKey: ["society", "capabilities"] });
        }

        if (env.event_name === "ActionApprovalRequired") {
          const p = env.payload as {
            mission_id?: unknown;
            tool_name?: unknown;
          };
          if (
            typeof p.mission_id === "string" &&
            p.mission_id.length > 0 &&
            typeof p.tool_name === "string" &&
            p.tool_name.length > 0
          ) {
            pushToast(
              "warning",
              translate("mission_tool_approvals.toast_pending")
                .replace("{tool}", p.tool_name)
                .replace("{mission}", p.mission_id),
            );
            window.dispatchEvent(
              new CustomEvent("jarvis:mission-tool-approval", { detail: p }),
            );
          }
        }

        if (env.event_name === "AchievementUnlocked") {
          const p = env.payload as {
            achievement_id?: string;
            title?: string;
            tier?: string;
          };
          if (typeof p.title === "string" && p.title.length > 0) {
            // The id is the stable code (dodaios/board/achievements.py); a
            // catalog entry this build has no translation for keeps its title.
            const title = backendMessage(
              translate,
              "use_web_socket.achievement_title",
              typeof p.achievement_id === "string" ? p.achievement_id : "",
              null,
              p.title,
            );
            pushToast("success", fill(translate("use_web_socket.achievement_toast"), { title }));
          }
          // Local custom event: AchievementGrid listens for it and invalidates
          // the React Query list, so the unlock becomes visible immediately.
          window.dispatchEvent(
            new CustomEvent("jarvis:achievement-unlocked", { detail: p }),
          );
        }
      },
    });
    client.connect();
    singleton = client;

    return () => {
      clearDictationLevel();
      clearVoiceInputLevel("native");
      clearVoiceOutputLevel("native");
      client.close();
      singleton = null;
      mounted.current = false;
    };
  }, [
    setConnected,
    setWarming,
    pushEvent,
    setVoice,
    setVoiceReady,
    setTranscription,
    pushMessage,
    setChatThinking,
    setActiveSection,
    setBrainProvider,
    pushToast,
    onPermissionEvent,
    onMicrophoneEvent,
    seedPermissionToast,
    queryClient,
  ]);
}

/** The payload of a `DictationTranscript` event. */
interface DictationTranscriptPayload {
  text?: string;
  is_final?: boolean;
  target?: string;
  /** Set when the backend waits to hear what this window did with the text. */
  delivery_id?: string;
  /** Stable words agreed upon so far during live streaming. */
  committed_text?: string;
  /** Provisional trailing words currently being spoken. */
  interim_text?: string;
}

/** What this window did with a dictation routed into the app. */
type DictationDeliveryAnswer = "field" | "terminal" | "composer" | "inactive" | "none";

/**
 * Tell the backend what became of a routed transcript.
 *
 * The backend acts on the answers: when no window of the app has the keyboard
 * (`inactive` from all of them), it pastes the text into whatever does. So a
 * window answers every transcript that carries an id, and answers truthfully:
 * `inactive` from the window that did insert would paste the text twice.
 */
function answerDictationDelivery(
  payload: DictationTranscriptPayload,
  result: DictationDeliveryAnswer,
): void {
  const id = typeof payload.delivery_id === "string" ? payload.delivery_id : "";
  if (!id) return;
  getWSClient()?.send({ type: "command", action: "dictation_delivery", payload: { id, result } });
}

/**
 * The text key for why a transcription failed. A reason this build does not
 * know gets the general sentence, never the reported value itself.
 */
function dictationFailureKey(reason: unknown): string {
  const known = (STT_FAILURE_REASONS as readonly string[]).includes(String(reason));
  return `dictation.failure.${known ? String(reason) : "unknown"}`;
}

/** End a dictation of this window whose result can no longer be trusted to arrive. */
function failOpenDictation(): void {
  clearDictationLevel();
  useEventStore.setState({ dictationCapture: "idle" });
  const store = useEventStore.getState();
  if (store.dictationPhase !== "idle") store.finishDictation("", "failed");
}

/**
 * Put the text of a finished dictation where it belongs.
 *
 * Kept apart from `TranscriptionUpdate` so a live-voice transcript never
 * lands in a text box. Each dictation sends exactly one transcript, and it is
 * final; anything else is ignored.
 *
 * The server fans the event out to every connected UI. Background tabs and
 * windows are observers: letting each one write into its own target is how
 * one utterance gets pasted into several places. Two kinds of window act:
 *
 *  - The window with the composer whose microphone button started the
 *    dictation, focused or not: the words were spoken into that box, and
 *    looking at another program while they are transcribed must not lose
 *    them. Empty text is left for `DictationCompleted`, which knows whether
 *    nothing was said or the transcription failed.
 *  - Otherwise the visible, focused window, for a transcript the backend
 *    routed into this app (`isForThisWindow`). The text goes into the focused
 *    field. When no field takes it, it is handed to the chat composers, and
 *    when none of those is on screen either the person is told, because a
 *    delivery reported to a component that is not there is a dictation that
 *    vanishes without a word (see lib/dictationTarget.ts).
 */
function routeDictationTranscript(payload: DictationTranscriptPayload): void {
  const text = typeof payload.text === "string" ? payload.text : "";
  const store = useEventStore.getState();
  if (payload.is_final !== true) {
    if (text.trim() && store.dictationCapture === "starting") {
      useEventStore.setState({ dictationCapture: "recording" });
    }
    if (store.dictationOwner !== null && store.dictationPhase === "recording") {
      const committed =
        typeof payload.committed_text === "string" ? payload.committed_text : "";
      const interim =
        typeof payload.interim_text === "string" ? payload.interim_text : "";
      if (committed || interim) {
        store.updateDictationLive(committed, interim);
      } else if (text.trim()) {
        store.updateDictationLive("", text.trim());
      }
    }
    return;
  }
  if (store.dictationOwner !== null && store.dictationPhase !== "idle") {
    if (text.trim()) store.finishDictation(text, "text");
    return;
  }
  if (!isForThisWindow(payload, false)) return;
  if (!documentOwnsDictation()) {
    answerDictationDelivery(payload, "inactive");
    return;
  }
  const delivered = deliverDictationText(text);
  if (delivered !== "none") {
    answerDictationDelivery(payload, delivered);
    return;
  }
  store.finishDictation(text, "text");
  if (!document.querySelector("[data-jarvis-chat-input]")) {
    store.pushToast("info", translate("use_web_socket.dictation_nowhere"));
    answerDictationDelivery(payload, "none");
    return;
  }
  answerDictationDelivery(payload, "composer");
}

function isVoiceState(v: unknown): v is VoiceState {
  // Derived from the union's own member list, never a second hand-kept literal
  // set: a supervisor state this guard rejects is dropped in silence and the
  // indicator freezes on whatever it showed before (BUG-008 class).
  return typeof v === "string" && (VOICE_STATES as readonly string[]).includes(v);
}
