"""REST API for user-facing app settings that the live runtime must honour.

Covers the Reply Language pin (desktop "Languages" view → Reply Language) and
the custom Wake Word (desktop "Settings" → Wake Word panel).

Endpoints:
    GET /api/settings/reply-language  → {"language": ..., "options": [...]}
    PUT /api/settings/reply-language  → switch the live BrainManager + persist
    GET /api/settings/wake-word       → {phrase, engine, custom_model_path,
                                         fuzzy_match_ratio, engines,
                                         instant_phrases, local_whisper_available}
    PUT /api/settings/wake-word       → persist to jarvis.toml [trigger.wake_word]
                                         (+ resolved-plan preview); restart required
    GET /api/settings/keybinds/held   → live modifier keys currently held
                                         ({available, tokens, reason})

Why a dedicated route (not localStorage): the reply language has to reach the
BrainManager so ``_build_system_prompt`` can emit the language directive — the
choice was previously stranded in the browser and silently ignored. Both the
voice and the chat path share one BrainManager, so this single setter covers
both. Mirrors the provider-switch pattern in ``provider_routes.py``.

Wired into the WebServer in ``server.py::_build_app`` via
    from .settings_routes import router as settings_router
    app.include_router(settings_router)
"""

# ruff: noqa: E402, F401

from __future__ import annotations

import logging

from fastapi import APIRouter

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/settings", tags=["settings"])

# Names the moved code reads through this module at call time, so a patch on it takes effect.
import threading

from dodaios.brain.manager import SUPPORTED_REPLY_LANGUAGES
from dodaios.core.music_constants import (
    MUSIC_PLAYBACK_BACKGROUND,
    MUSIC_PLAYBACK_MODES,
    MUSIC_PLUGIN_IDS,
    MUSIC_SERVICE_AUTO,
    MUSIC_SERVICES,
)
from dodaios.ui.overlay_styles import normalize_overlay_style
from dodaios.ui.web.error_text import LOG_HINT
from dodaios.ui.web.lifecycle_guard import require_interactive_desktop_action
from dodaios.ui.web.settings_routes import (
    audio_bar,
    system,
    voice_language,
    wake_keybinds,
)
from dodaios.ui.web.settings_routes.audio_bar import (
    _BAR_SIZE_DEFAULT,
    _SILENCE_WINDOW_AUTOMATIC,
    _SILENCE_WINDOW_DEFAULT,
    _SILENCE_WINDOW_MAX,
    _SILENCE_WINDOW_MIN,
    _TTS_VOLUME_DEFAULT,
    AUDIO_AUTO_DEVICE,
    ApprovalModesBody,
    AudioDeviceSelectBody,
    BarSizeBody,
    BoolToggleBody,
    SilenceWindowBody,
    TtsVolumeBody,
    _audio_device_available_in_live_table,
    _current_silence_window_ms,
    _current_tts_volume,
    _mute_music_permission,
    _normalise_silence_window_ms,
    _permission_modes,
    _selected_audio_devices,
    _speaker_pipeline,
    get_approval_modes,
    get_audio_devices,
    get_bar_follow_cursor,
    get_bar_persistent,
    get_bar_size,
    get_browser_login,
    get_mute_music,
    get_silence_window,
    get_sound_effects,
    get_speaker_mute,
    get_tts_speak_calls,
    get_tts_volume,
    put_approval_modes,
    put_audio_devices,
    put_bar_follow_cursor,
    put_bar_persistent,
    put_bar_size,
    put_browser_login,
    put_mute_music,
    put_silence_window,
    put_sound_effects,
    put_tts_speak_calls,
    put_tts_volume,
    toggle_speaker_mute,
)
from dodaios.ui.web.settings_routes.system import (
    _OVERLAY_STYLES,
    AgentBriefsBody,
    AgentInstructionsBody,
    AutostartBody,
    BackgroundBody,
    BriefGlossaryWord,
    OpenExternalBody,
    OpenPathBody,
    OverlayStyleBody,
    ResolvePathBody,
    SystemPromptBody,
    _agent_briefs_payload,
    _agent_instructions_payload,
    _autostart_components,
    _autostart_payload,
    _background_payload,
    _brief_glossary,
    _project_entries_for_open,
    _run_off_pool,
    _running_mission_summaries,
    _sanitized_folders,
    _system_prompt_payload,
    delete_agent_briefs,
    delete_agent_instructions,
    delete_system_prompt,
    get_agent_briefs,
    get_agent_instructions,
    get_assistant_name,
    get_autostart,
    get_background,
    get_file_launchers,
    get_input_isolation,
    get_overlay_style,
    get_system_prompt,
    open_external,
    open_local_path,
    put_agent_briefs,
    put_agent_instructions,
    put_autostart,
    put_background,
    put_overlay_style,
    put_system_prompt,
    resolve_local_path,
    restart_app,
    restart_unelevated,
    unlearn_brief_glossary_word,
)
from dodaios.ui.web.settings_routes.voice_language import (
    _REALTIME_SURFACE_HANDSHAKE_FLOOR_S,
    _STT_LANGUAGES,
    _SUBTITLE_LANGUAGES,
    _UI_LANGUAGES,
    _UI_THEMES,
    _WAKE_LANGUAGES,
    AppearanceBody,
    MusicSettingsBody,
    ReplyLanguageBody,
    SttLanguageBody,
    SubtitleLanguageBody,
    TeamProxyBody,
    UiLanguageBody,
    WakeLanguageBody,
    _background_player_available,
    _connected_music_services,
    _current_music,
    _current_stt_language,
    _current_subtitle_language,
    _current_ui_language,
    _current_ui_theme,
    _is_macos,
    _live_apply_stt_language,
    _live_apply_wake_plan,
    _realtime_available_provider,
    _realtime_handshake_budget_s,
    _realtime_model_label,
    _realtime_provider_display,
    _realtime_requires_webrtc_offer,
    _realtime_transport_offer_ready,
    _require_brain,
    _resolve_cfg,
    _webrtc_start_event_required,
    get_appearance,
    get_music_settings,
    get_reply_language,
    get_stt_language,
    get_subtitle_language,
    get_team_proxy,
    get_ui_language,
    get_voice_mode,
    get_wake_language,
    put_appearance,
    put_music_settings,
    put_reply_language,
    put_stt_language,
    put_subtitle_language,
    put_team_proxy,
    put_ui_language,
    put_wake_language,
)
from dodaios.ui.web.settings_routes.wake_keybinds import (
    _KEYBIND_SUGGESTIONS,
    _LOCAL_SPEECH_PACKAGE,
    _MIC_STATE_REASON,
    WAKE_HINT_CODES,
    WAKE_MESSAGE_CODES,
    KeybindBody,
    WakeActivationBody,
    WakeWordBody,
    _ask_input_monitoring_for_saved_shortcut,
    _ask_microphone_for_wake_switch,
    _available_suggestions,
    _blocked_mic_level_result,
    _config,
    _download_local_wake_model,
    _keybind_values,
    _local_microphone_capture_ready,
    _local_speech_install,
    _local_speech_install_lock,
    _local_speech_ready,
    _local_wake_model_cached,
    _local_wake_model_name,
    _local_whisper_available,
    _microphone_block_fields,
    _microphone_service,
    _microphone_state_value,
    _run_local_speech_install,
    download_wake_model,
    enable_local_speech,
    enable_local_speech_status,
    get_keybind_held,
    get_keybinds,
    get_wake_word,
    put_keybind,
    put_wake_word,
    set_wake_activation,
    wake_mic_level,
    wake_word_self_test,
)

router.include_router(voice_language.router)
router.include_router(wake_keybinds.router)
router.include_router(system.router)
router.include_router(audio_bar.router)
