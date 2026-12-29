import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { ArrowUp, AudioLines, Plus, Reply, X } from "lucide-react";

import { AgentMark } from "@/components/agentic/AgentMark";
import { useAgentChat, useAgentChatApi } from "@/components/agentchat/AgentChatStoreContext";
import { ChatAttachmentStrip } from "@/components/agentchat/ChatAttachmentStrip";
import {
  COMPOSER_CONTROL_CLASS,
  ComposerBrainPicker,
  type BrainSection,
} from "@/components/agentchat/ComposerBrainPicker";
import { ComposerTypeahead } from "@/components/agentchat/ComposerTypeahead";
import { DictationBar, DictationButton } from "@/components/agentchat/DictationButton";
import { brainValue, shortModelLabel, splitBrainValue } from "@/components/agentchat/brainValue";
import { effortLabel } from "@/components/agentchat/AgentComposer";
import { choicesInText } from "@/components/agentchat/composerChips";
import { rememberSentPreviews } from "@/components/agentchat/sentPreviews";
import type { ToolChoice } from "@/components/agentchat/toolChoices";
import { releaseHeldFiles, restoreHeldFiles, useChatAttachments } from "@/components/agentchat/useChatAttachments";
import { useComposerDictation } from "@/components/agentchat/useComposerDictation";
import { useComposerEffort } from "@/components/agentchat/useComposerEffort";
import { useComposerTypeahead } from "@/components/agentchat/useComposerTypeahead";
import { useVoiceModeSwitch } from "@/components/home/assistantStatus";
import { NodeRequestChip, nodeRequestMessage } from "@/components/nodes/NodeRequestChip";
import type { NodeType } from "@/components/nodes/nodeModel";
import { ProviderLogo } from "@/components/providers/ProviderLogo";
import { Combobox, type ComboboxGroup, type ComboboxOption } from "@/components/ui/combobox";
import { useT } from "@/i18n";
import { isApiRunner, preloadLocalModel, type CuratedModel } from "@/lib/agentChatApi";
import { offeredModels, useSavedHiddenModels } from "@/lib/agentProviderPrefs";
import { rankModels } from "@/lib/modelRanking";
import { cn } from "@/lib/utils";
import { warmVoiceCall } from "@/lib/voiceApi";
import type { ProviderOption } from "@/store/agentChat";
import { useEventStore } from "@/store/events";
import { toReplyPayload, type ReplyReference } from "./DodaiosMessageActions";

export interface DodaiosComposerProps {
  autoFocus?: boolean;
  className?: string;
  /** Earlier chat message currently quoted for inline reply. */
  replyTo?: ReplyReference | null;
  /** Dismiss the active inline reply preview bar. */
  onClearReply?: () => void;
  /** Restore the inline reply preview if sending failed. */
  onRestoreReply?: (ref: ReplyReference) => void;
  /** Incremented by the chat view when Reply is clicked so the textarea focuses. */
  focusSignal?: number;
}

/**
 * Clean rounded bottom composer for Dodaios ("Message Dodaios...").
 *
 * Preserves all essential orchestrator controls:
 *  - "+" attachment button (+ drag & drop)
 *  - Dictation mic button
 *  - Voice Call button (full Voice mode & live CallWindow)
 *  - All models selector (ComposerBrainPicker)
 *  - Reasoning effort selector
 *  - "@" list of agents, node types and connected plugins
 *  - Send button
 */
export function DodaiosComposer({
  autoFocus = false,
  className,
  replyTo = null,
  onClearReply,
  onRestoreReply,
  focusSignal = 0,
}: DodaiosComposerProps) {
  const t = useT();
  const store = useAgentChatApi();
  const activeSessionId = useAgentChat((s) => s.activeSessionId);
  const surface = useAgentChat((s) => s.surface);
  const catalog = useAgentChat((s) => s.catalog);
  const catalogStale = useAgentChat((s) => s.catalogStale);
  const catalogError = useAgentChat((s) => s.catalogError);
  const connections = useAgentChat((s) => s.connections);
  const liveModels = useAgentChat((s) => s.liveModels);
  const draft = useAgentChat((s) => s.draft);
  const lastError = useAgentChat((s) => s.lastError);
  const locks = useAgentChat((s) => s.locks);
  const setDraft = useAgentChat((s) => s.setDraft);
  const loadModels = useAgentChat((s) => s.loadModels);
  const loadCatalog = useAgentChat((s) => s.loadCatalog);
  const send = useAgentChat((s) => s.send);

  const savedHidden = useSavedHiddenModels((s) => s.hidden);
  const connected = useEventStore((s) => s.connected);
  const voiceMode = useVoiceModeSwitch();

  const [value, setValue] = useState("");
  const [choices, setChoices] = useState<ToolChoice[]>([]);
  const [nodeType, setNodeType] = useState<NodeType>();
  const [attachError, setAttachError] = useState("");
  const cardRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!catalog || catalogStale) void loadCatalog();
  }, [catalog, catalogStale, loadCatalog]);

  useEffect(() => {
    if (autoFocus) textareaRef.current?.focus();
  }, [autoFocus]);

  useEffect(() => {
    if (focusSignal > 0) textareaRef.current?.focus();
  }, [focusSignal]);

  // Auto-resize textarea cleanly up to max-height.
  useEffect(() => {
    const el = textareaRef.current;
    if (!el || globalThis.CSS?.supports?.("field-sizing", "content")) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 192)}px`;
  }, [value]);

  const providers = useMemo<ProviderOption[]>(() => {
    void catalog;
    void connections;
    return store.getState().providerOptions();
  }, [catalog, connections, store]);
  const provider = providers.find((p) => p.id === draft.provider) ?? null;

  // Only "@": this box sends a slash command as plain text, so it offers none.
  const triggers = useMemo(() => (provider?.typeahead ?? []).filter((char) => char === "@"), [provider]);
  const addChoice = useCallback(
    (choice: ToolChoice) => setChoices((rows) => [...rows.filter((row) => row.id !== choice.id), choice]),
    [],
  );
  const typeahead = useComposerTypeahead(
    textareaRef,
    value,
    setValue,
    {
      surface,
      provider: draft.provider,
      cwd: draft.cwd,
      triggers,
      model: draft.model,
      stance: draft.permissionMode,
      nodes: surface === "jarvis",
    },
    undefined,
    setNodeType,
    addChoice,
  );

  const onAttachProblem = useCallback(
    (message: string, severity: "warning" | "error") => {
      setAttachError(severity === "warning" ? t("agent_chat.attach_nothing") : message);
    },
    [t],
  );

  const files = useChatAttachments(
    {
      sessionId: activeSessionId,
      cwd: draft.cwd,
      provider: draft.provider,
      surface,
    },
    onAttachProblem,
    { owner: store, key: activeSessionId ?? "" },
  );

  const onSend = useCallback(async () => {
    const content = value.trim();
    if (!content && (nodeType || files.attachments.length === 0)) return;
    if (files.analyzing > 0) return;
    const held = files.take();
    if (!content && held.attachments.length === 0) return;
    rememberSentPreviews(held.attachments, held.previews);

    const prevText = value;
    const activeReply = replyTo;
    const tools = choicesInText(content, choices).map((row) => row.id);
    const message = nodeType ? nodeRequestMessage(nodeType, content) : content;
    setValue("");
    setChoices([]);
    setNodeType(undefined);
    setAttachError("");
    if (activeReply) onClearReply?.();

    const result = activeReply || tools.length
      ? await send(message, held.attachments, tools, undefined, undefined, activeReply ? toReplyPayload(activeReply) : undefined)
      : await send(message, held.attachments);
    if (result === "failed" || (result === undefined && store.getState().lastError)) {
      setValue(prevText);
      setChoices(choices);
      setNodeType(nodeType);
      restoreHeldFiles(store, activeSessionId ?? "", held);
      if (activeReply) onRestoreReply?.(activeReply);
    } else {
      releaseHeldFiles(held);
    }
  }, [value, choices, nodeType, files, send, store, activeSessionId, replyTo, onClearReply, onRestoreReply]);

  const dictation = useComposerDictation(setValue, () => void onSend(), { ref: textareaRef, value });

  // Keep chat model preparation off the microphone path.
  const shouldPreload = !dictation.awaitingText && value.trim().length > 0;
  useEffect(() => {
    if (shouldPreload) preloadLocalModel(draft.provider, draft.model);
  }, [shouldPreload, draft.provider, draft.model]);

  const providerMark = useCallback(
    (p: ProviderOption) =>
      p.agentMark ? (
        <AgentMark agent={p.agentMark} label={p.label} logoUrl={p.logoUrl} variant="plain" size="sm" />
      ) : (
        <ProviderLogo providerId={p.id} label={p.label} size="sm" />
      ),
    [],
  );

  const anyProviderConnected = useMemo(() => providers.some((p) => p.connected), [providers]);
  const noProviderReady = useMemo(() => {
    if (!catalog || providers.length === 0) return false;
    const anyRealConnected = providers.some((p) => p.connected && (!p.keyless || p.active));
    if (anyRealConnected) return false;
    return !provider || !provider.connected;
  }, [catalog, providers, provider]);
  const brainProviders = useMemo<ProviderOption[]>(() => {
    return anyProviderConnected ? providers.filter((p) => p.connected) : providers;
  }, [providers, anyProviderConnected]);

  const brainSections = useMemo<BrainSection[]>(
    () =>
      brainProviders.map((p) => ({
        id: p.id,
        family: p.family,
        access: p.keyless ? "local" : isApiRunner(p.runner) ? "api" : "subscription",
        label: p.label,
        icon: providerMark(p),
        muted: !p.connected,
      })),
    [brainProviders, providerMark],
  );

  const brainGroups = useMemo<ComboboxGroup[]>(() => {
    return brainProviders.map((p) => {
      const liveList = liveModels[p.id];
      const listed = p.models_source === "live" && liveList && liveList.length ? liveList : (p.curated_models ?? []);
      const models = offeredModels(p, listed, p.id === draft.provider ? draft.model : "", savedHidden);
      const disabled = !p.connected;
      const hint = disabled
        ? p.cli_installed === false
          ? t("agent_chat.provider_not_installed")
          : t("agent_chat.provider_connect")
        : undefined;
      const toOption = (m: CuratedModel): ComboboxOption => ({
        value: brainValue(p.id, m.id),
        label: m.label || m.id,
        triggerLabel: shortModelLabel(m.label || m.id, p.label),
        description: m.note ? `${p.label} · ${m.note}` : p.label,
        hint,
        disabled,
        searchText: `${p.label} ${m.id}`,
      });
      const { current, older } = rankModels(models.filter((m) => m.id));
      return {
        id: p.id,
        label: p.label,
        options:
          current.length || older.length
            ? current.map(toOption)
            : [{ value: brainValue(p.id, ""), label: p.label, hint, disabled, searchText: `${p.label} ${p.family}` }],
        more: older.length ? { label: t("agent_chat.older_models"), options: older.map(toOption) } : undefined,
      };
    });
  }, [brainProviders, liveModels, t, draft.provider, draft.model, savedHidden]);

  const modelList = useMemo(() => {
    if (!provider) return [];
    const liveList = liveModels[provider.id];
    return provider.models_source === "live" && liveList && liveList.length
      ? liveList
      : (provider.curated_models ?? []);
  }, [provider, liveModels]);

  const { showEffort, effortMenuGroups } = useComposerEffort({
    provider,
    modelList,
    draftModel: draft.model,
    draftEffort: draft.effort,
    setDraft,
    formatLabel: effortLabel,
    t,
  });

  const handleBrowseModels = useCallback((id: string) => void loadModels(id), [loadModels]);
  const handleBrainChange = useCallback(
    (v: string) => {
      const [nextProvider, nextModel] = splitBrainValue(v);
      void setDraft(
        nextProvider !== draft.provider ? { provider: nextProvider, model: nextModel } : { model: nextModel },
      );
    },
    [draft.provider, setDraft],
  );
  const handleLocalModelReady = useCallback(
    (model: string) => {
      void setDraft({ provider: "ollama", model });
      void loadCatalog();
    },
    [setDraft, loadCatalog],
  );
  const brainFallbackLabel = catalogError
    ? t("agent_chat.catalog_unavailable")
    : provider
      ? draft.model || provider.label
      : t("agent_chat.pick_provider");

  const hasDraft = value.trim().length > 0 || (!nodeType && files.attachments.length > 0) || dictation.awaitingText;
  const canSend = connected && files.analyzing === 0 && hasDraft;

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (typeahead.onKeyDown(event)) return;
    if (nodeType && event.key === "Backspace" && !value) {
      event.preventDefault();
      setNodeType(undefined);
      return;
    }
    if (event.key === "Escape" && dictation.dictating) {
      event.preventDefault();
      dictation.cancel();
      return;
    }
    if (event.key === "Escape" && replyTo && onClearReply) {
      event.preventDefault();
      onClearReply();
      return;
    }
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      if (dictation.awaitingText) {
        dictation.stopAndSend();
      } else if (canSend) {
        if (dictation.dictating) dictation.stop();
        void onSend();
      }
    }
  };

  return (
    <div
      ref={cardRef}
      data-testid="dodaios-composer"
      data-tour="chat-composer"
      data-dragging={files.dragging ? "true" : undefined}
      {...files.dragHandlers}
      className={cn("dodaios-composer-card relative flex flex-col", className)}
    >
      {files.dragging && (
        <div
          data-testid="dodaios-composer-drop-overlay"
          aria-hidden
          className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center rounded-[inherit] border-2 border-dashed border-accent/70 bg-card/95 text-sm font-medium text-foreground"
        >
          {t("agent_chat.attach_drop_hint")}
        </div>
      )}

      {replyTo && (
        <div
          data-testid="dodaios-composer-reply"
          className="dodaios-composer-reply flex items-center gap-2.5 px-3.5 py-2"
        >
          <span className="h-7 w-[2.5px] shrink-0 rounded-full bg-foreground/45" aria-hidden />
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1.5 text-[11px] font-medium text-muted-foreground">
              <Reply className="h-3 w-3 shrink-0" strokeWidth={2} aria-hidden />
              <span>
                {replyTo.author === "user" ? "Replying to yourself" : "Replying to Dodaios"}
              </span>
            </div>
            <div
              data-testid="dodaios-composer-reply-excerpt"
              className="truncate text-xs text-foreground/85"
            >
              {replyTo.excerpt}
            </div>
          </div>
          {onClearReply && (
            <button
              type="button"
              onClick={onClearReply}
              aria-label="Cancel reply"
              title="Cancel reply"
              data-testid="dodaios-composer-reply-dismiss"
              className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
            >
              <X className="h-3.5 w-3.5" strokeWidth={2} aria-hidden />
            </button>
          )}
        </div>
      )}

      {(files.attachments.length > 0 || files.pending.length > 0 || files.analyzing > 0) && (
        <div className="px-3 pt-2.5">
          <ChatAttachmentStrip
            attachments={files.attachments}
            pending={files.pending}
            analyzing={files.analyzing}
            onRemove={files.remove}
            onRemovePending={files.removePending}
            previews={files.previews}
            look="thumbnail"
          />
        </div>
      )}

      {nodeType && (
        <div className="px-3.5 pt-3">
          <NodeRequestChip
            type={nodeType}
            onRemove={() => {
              setNodeType(undefined);
              textareaRef.current?.focus();
            }}
          />
        </div>
      )}

      {noProviderReady && (
        <div
          data-testid="dodaios-composer-no-provider"
          className="flex flex-wrap items-center justify-between gap-2 border-b border-border/70 px-3.5 py-2 text-xs text-muted-foreground"
        >
          <span>{t("agent_chat.no_provider_banner")}</span>
          <button
            type="button"
            data-testid="dodaios-composer-connect-ai"
            onClick={() => useEventStore.getState().setActiveSection("apikeys")}
            className="rounded-md border border-border bg-secondary/70 px-2.5 py-1 text-xs font-medium text-foreground transition-colors hover:bg-secondary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {t("agent_chat.connect_ai_action")}
          </button>
        </div>
      )}

      <textarea
        ref={textareaRef}
        rows={1}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={handleKeyDown}
        onKeyUp={typeahead.refresh}
        onClick={typeahead.refresh}
        onBlur={typeahead.blur}
        onPaste={files.onPaste}
        placeholder={nodeType ? t(`nodes.new.ask.${nodeType}`) : "Message Dodaios..."}
        aria-label="Message Dodaios"
        data-testid="dodaios-composer-input"
        className="dodaios-composer-textarea"
      />

      <input
        ref={fileInputRef}
        type="file"
        multiple
        className="sr-only"
        tabIndex={-1}
        onChange={(event) => {
          const picked = Array.from(event.currentTarget.files ?? []);
          event.currentTarget.value = "";
          if (picked.length > 0) files.attachFiles(picked);
        }}
      />

      <div className="flex items-center justify-between gap-2 px-2.5 pb-2.5 pt-1" data-testid="dodaios-composer-bar">
        {dictation.dictating || dictation.finishing ? (
          <DictationBar
            dictating={dictation.dictating}
            transcribing={dictation.finishing}
            sendQueued={dictation.sendQueued}
            onStop={dictation.stop}
            onCancel={dictation.cancel}
            stopLabel={t("chats_view.dictation_stop")}
          />
        ) : (
          <>
            {/* Left controls: + attach, dictation mic, voice call */}
            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                disabled={!connected}
                aria-label={t("agent_chat.attach_file") || "Attach files"}
                title="Attach files"
                data-testid="dodaios-composer-attach"
                className="inline-flex h-8 w-8 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary/80 hover:text-foreground disabled:opacity-50"
              >
                <Plus className="h-4 w-4" />
              </button>

              {!voiceMode.live && (
                <DictationButton
                  dictating={dictation.dictating}
                  transcribing={dictation.finishing}
                  sendQueued={dictation.sendQueued}
                  onToggle={dictation.toggle}
                  onCancel={dictation.cancel}
                  disabled={!connected || dictation.micHeld}
                  startLabel={t("chats_view.dictation_start")}
                  stopLabel={t("chats_view.dictation_stop")}
                  shape="round"
                  idleClassName="h-8 w-8 [&>svg]:h-4 [&>svg]:w-4"
                />
              )}

              {!voiceMode.live && (
                <button
                  type="button"
                  onClick={voiceMode.enter}
                  onPointerEnter={() => warmVoiceCall()}
                  onFocus={() => warmVoiceCall()}
                  disabled={voiceMode.busy}
                  aria-label={t("assistant_chat.voice_enter") || "Start voice call"}
                  title="Start voice call"
                  data-testid="dodaios-composer-voice"
                  className="inline-flex h-8 w-8 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-secondary/80 hover:text-foreground disabled:opacity-50"
                >
                  <AudioLines className="h-4 w-4" />
                </button>
              )}
            </div>

            {/* Right controls: model picker, reasoning effort */}
            <div
              data-testid="dodaios-composer-controls"
              className="dodaios-composer-controls ml-auto flex min-w-0 items-center gap-1.5"
            >
              <ComposerBrainPicker
                value={noProviderReady ? "" : brainValue(draft.provider, draft.model)}
                groups={brainGroups}
                sections={brainSections}
                currentSection={draft.provider}
                onBrowse={handleBrowseModels}
                onChange={handleBrainChange}
                ariaLabel={t("agent_chat.pick_model")}
                fallbackLabel={noProviderReady ? t("agent_chat.connect_ai_action") : brainFallbackLabel}
                searchPlaceholder={t("agent_chat.search_models")}
                triggerPrefix={!noProviderReady && provider ? providerMark(provider) : undefined}
                disabled={!catalog || (Boolean(locks?.provider) && Boolean(locks?.model))}
                title={locks?.model ?? locks?.provider}
                chevron={!showEffort}
                className="min-w-0 max-w-[210px]"
                onLocalModelReady={handleLocalModelReady}
              />

              {showEffort && (
                <span className="inline-flex min-w-0 shrink-0" title={locks?.effort}>
                  <Combobox
                    value={draft.effort}
                    groups={effortMenuGroups}
                    onChange={(v) => void setDraft({ effort: v })}
                    ariaLabel={t("agent_chat.pick_effort")}
                    fallbackLabel={effortLabel(draft.effort, t)}
                    disabled={Boolean(locks?.effort)}
                    testId="dodaios-composer-effort"
                    triggerHint={false}
                    panelMinWidth={200}
                    className={cn(COMPOSER_CONTROL_CLASS, "text-muted-foreground")}
                  />
                </span>
              )}
            </div>
          </>
        )}

        <button
          type="button"
          onClick={() => {
            if (dictation.awaitingText) dictation.stopAndSend();
            else {
              if (dictation.dictating) dictation.stop();
              void onSend();
            }
          }}
          disabled={!canSend}
          aria-label={t("agent_chat.send") || "Send"}
          title="Send"
          data-testid="dodaios-composer-send"
          className={cn(
            "inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full transition-colors",
            canSend
              ? "bg-foreground text-background hover:opacity-90"
              : "bg-secondary text-muted-foreground/60",
          )}
        >
          <ArrowUp className="h-4 w-4" strokeWidth={2.25} />
        </button>
      </div>

      {(attachError || lastError) && (
        <div className="flex flex-col gap-1 px-3.5 pb-2.5 text-xs text-destructive" role="alert">
          {attachError && <span data-testid="dodaios-composer-attach-error">{attachError}</span>}
          {lastError && <span data-testid="dodaios-composer-error">{lastError}</span>}
        </div>
      )}

      <ComposerTypeahead
        anchorRef={cardRef}
        open={typeahead.open}
        trigger={typeahead.token?.trigger ?? null}
        items={typeahead.items}
        loading={typeahead.loading}
        activeIndex={typeahead.activeIndex}
        onHover={typeahead.setActiveIndex}
        onPick={typeahead.pick}
      />
    </div>
  );
}
