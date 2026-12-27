"""Read-only CoreAudio output-activity probe for macOS wake echo guarding.

Inspects only CoreAudio HAL / AudioToolbox routing and activity metadata
(default output device, ``isRunningSomewhere``, mute, volume, transport,
jack/data-source, and output stream terminal type). Never opens an audio
stream, installs an IOProc, creates a process tap, captures playback PCM,
or triggers any macOS TCC privacy prompt.
"""

from __future__ import annotations

import logging
import math
import struct
import sys
import threading
from dataclasses import dataclass
from typing import Any, Protocol

_log = logging.getLogger(__name__)

_SYSTEM_OBJECT = 1  # kAudioObjectSystemObject
_OBJECT_UNKNOWN = 0  # kAudioObjectUnknown
_ELEMENT_MAIN = 0  # kAudioObjectPropertyElementMain / ElementMaster
_AUDIBLE_VOLUME_FLOOR = 0.001

# Verified CoreAudio FourCCs (Apple AudioHardwareBase.h / AudioHardware.h / AudioServices.h).
_SCOPE_GLOBAL = "glob"
_SCOPE_OUTPUT = "outp"

_PROP_DEFAULT_OUTPUT = "dOut"  # kAudioHardwarePropertyDefaultOutputDevice
_PROP_DEFAULT_INPUT = "dIn "  # kAudioHardwarePropertyDefaultInputDevice
_PROP_DEVICE_ALIVE = "livn"  # kAudioDevicePropertyDeviceIsAlive
_PROP_RUNNING_SOMEWHERE = "gone"  # kAudioDevicePropertyDeviceIsRunningSomewhere (global scope!)
_PROP_STREAMS = "stm#"  # kAudioDevicePropertyStreams
_PROP_TERMINAL_TYPE = "term"  # kAudioStreamPropertyTerminalType
_PROP_MUTE = "mute"  # kAudioDevicePropertyMute
_PROP_VIRTUAL_MAIN_VOLUME = "vmvc"  # kAudioHardwareServiceDeviceProperty_VirtualMainVolume
_PROP_VOLUME_SCALAR = "volm"  # kAudioDevicePropertyVolumeScalar
_PROP_TRANSPORT_TYPE = "tran"  # kAudioDevicePropertyTransportType
_PROP_DATA_SOURCE = "ssrc"  # kAudioDevicePropertyDataSource
_PROP_JACK_CONNECTED = "jack"  # kAudioDevicePropertyJackIsConnected

_TRANSPORT_BUILTIN = "bltn"
_TRANSPORT_BLUETOOTH = "blue"
_TRANSPORT_BLUETOOTH_LE = "blea"
_TRANSPORT_VIRTUAL = "virt"
_DATASOURCE_HEADPHONES = "hdpn"
_TERMINAL_HEADPHONES = "hdph"
_TERMINAL_SPEAKER = "spkr"


def fourcc(code: str) -> int:
    """Pack a four-character ASCII CoreAudio code into a big-endian uint32."""
    raw = code.encode("ascii")
    if len(raw) != 4:
        raise ValueError(f"Expected 4-char ASCII FourCC, got {code!r}")
    return int(struct.unpack(">I", raw)[0])


def fourcc_text(value: int) -> str:
    """Decode a CoreAudio uint32 code into its four ASCII characters."""
    return struct.pack(">I", value & 0xFFFFFFFF).decode("ascii", "replace")


@dataclass(frozen=True, slots=True)
class MacOutputStatus:
    """Snapshot of the macOS default output device's acoustic playback state."""

    running: bool
    muted: bool
    volume: float | None
    transport: str
    headphone: bool
    duplex_with_input: bool


def output_likely_audible(status: MacOutputStatus | None) -> bool:
    """True when the default output is likely radiating speaker audio into the room."""
    if status is None or not status.running:
        return False
    if status.duplex_with_input or status.muted or status.headphone:
        return False
    if status.transport == _TRANSPORT_VIRTUAL:
        return False
    return (
        status.volume is None
        or not math.isfinite(status.volume)
        or status.volume > _AUDIBLE_VOLUME_FLOOR
    )


class _HalReader(Protocol):
    """Minimal read-only CoreAudio / AudioToolbox property reader contract."""

    def has_property(
        self, obj_id: int, selector: str, scope: str, element: int = _ELEMENT_MAIN
    ) -> bool: ...

    def get_u32(
        self, obj_id: int, selector: str, scope: str, element: int = _ELEMENT_MAIN
    ) -> int | None: ...

    def get_u32_array(
        self, obj_id: int, selector: str, scope: str, element: int = _ELEMENT_MAIN
    ) -> tuple[int, ...] | None: ...

    def get_f32(
        self, obj_id: int, selector: str, scope: str, element: int = _ELEMENT_MAIN
    ) -> float | None: ...

    def get_virtual_volume(self, device_id: int) -> float | None: ...


_MAX_U32_ARRAY = 4096
_reader_lock = threading.Lock()
_address_cls: Any | None = None
_reader_loaded = False
_cached_reader: _HalReader | None = None


def _get_address_cls() -> Any:
    """Return a single cached ctypes AudioObjectPropertyAddress struct class."""
    global _address_cls
    with _reader_lock:
        if _address_cls is not None:
            return _address_cls
        import ctypes  # noqa: PLC0415 - lazy so non-macOS avoids ctypes startup cost

        class _Address(ctypes.Structure):
            _fields_ = [
                ("mSelector", ctypes.c_uint32),
                ("mScope", ctypes.c_uint32),
                ("mElement", ctypes.c_uint32),
            ]

        _address_cls = _Address
        return _address_cls


class _CtypesCoreAudioReader:
    """In-process ctypes wrapper around CoreAudio (and optional AudioToolbox)."""

    def __init__(self, coreaudio: Any, audiotoolbox: Any | None = None) -> None:
        import ctypes  # noqa: PLC0415 - lazy so non-macOS avoids ctypes startup cost

        self._ctypes = ctypes
        self._addr_cls = _get_address_cls()
        addr_ptr = ctypes.POINTER(self._addr_cls)
        u32_ptr = ctypes.POINTER(ctypes.c_uint32)

        self._has_prop = coreaudio.AudioObjectHasProperty
        self._has_prop.argtypes = [ctypes.c_uint32, addr_ptr]
        self._has_prop.restype = ctypes.c_uint8

        self._get_size = coreaudio.AudioObjectGetPropertyDataSize
        self._get_size.argtypes = [
            ctypes.c_uint32,
            addr_ptr,
            ctypes.c_uint32,
            ctypes.c_void_p,
            u32_ptr,
        ]
        self._get_size.restype = ctypes.c_int32

        self._get_data = coreaudio.AudioObjectGetPropertyData
        self._get_data.argtypes = [
            ctypes.c_uint32,
            addr_ptr,
            ctypes.c_uint32,
            ctypes.c_void_p,
            u32_ptr,
            ctypes.c_void_p,
        ]
        self._get_data.restype = ctypes.c_int32

        self._ahs_has_prop: Any | None = None
        self._ahs_get_data: Any | None = None
        if audiotoolbox is not None:
            try:
                ahs_has = audiotoolbox.AudioHardwareServiceHasProperty
                ahs_has.argtypes = [ctypes.c_uint32, addr_ptr]
                ahs_has.restype = ctypes.c_uint8
                ahs_get = audiotoolbox.AudioHardwareServiceGetPropertyData
                ahs_get.argtypes = [
                    ctypes.c_uint32,
                    addr_ptr,
                    ctypes.c_uint32,
                    ctypes.c_void_p,
                    u32_ptr,
                    ctypes.c_void_p,
                ]
                ahs_get.restype = ctypes.c_int32
                self._ahs_has_prop = ahs_has
                self._ahs_get_data = ahs_get
            except AttributeError:
                _log.debug("AudioToolbox hardware service symbols unavailable", exc_info=True)

    def _addr(self, selector: str, scope: str, element: int) -> Any:
        return self._addr_cls(fourcc(selector), fourcc(scope), element)

    def has_property(
        self, obj_id: int, selector: str, scope: str, element: int = _ELEMENT_MAIN
    ) -> bool:
        addr = self._addr(selector, scope, element)
        return bool(self._has_prop(obj_id, self._ctypes.byref(addr)))

    def get_u32(
        self, obj_id: int, selector: str, scope: str, element: int = _ELEMENT_MAIN
    ) -> int | None:
        ct = self._ctypes
        addr = self._addr(selector, scope, element)
        out = ct.c_uint32(0)
        size = ct.c_uint32(ct.sizeof(out))
        status = self._get_data(obj_id, ct.byref(addr), 0, None, ct.byref(size), ct.byref(out))
        if status != 0 or size.value < ct.sizeof(out):
            return None
        return int(out.value)

    def get_u32_array(
        self, obj_id: int, selector: str, scope: str, element: int = _ELEMENT_MAIN
    ) -> tuple[int, ...] | None:
        ct = self._ctypes
        addr = self._addr(selector, scope, element)
        size = ct.c_uint32(0)
        if self._get_size(obj_id, ct.byref(addr), 0, None, ct.byref(size)) != 0:
            return None
        item_size = ct.sizeof(ct.c_uint32)
        count = size.value // item_size
        if count <= 0:
            return ()
        if count > _MAX_U32_ARRAY:
            return None
        buf = (ct.c_uint32 * count)()
        io_size = ct.c_uint32(ct.sizeof(buf))
        if self._get_data(obj_id, ct.byref(addr), 0, None, ct.byref(io_size), buf) != 0:
            return None
        actual = min(count, io_size.value // item_size)
        return tuple(int(buf[i]) for i in range(actual))

    def get_f32(
        self, obj_id: int, selector: str, scope: str, element: int = _ELEMENT_MAIN
    ) -> float | None:
        ct = self._ctypes
        addr = self._addr(selector, scope, element)
        out = ct.c_float(0.0)
        size = ct.c_uint32(ct.sizeof(out))
        status = self._get_data(obj_id, ct.byref(addr), 0, None, ct.byref(size), ct.byref(out))
        if status != 0 or size.value < ct.sizeof(out):
            return None
        val = float(out.value)
        return val if math.isfinite(val) else None

    def get_virtual_volume(self, device_id: int) -> float | None:
        if self._ahs_has_prop is None or self._ahs_get_data is None:
            return None
        ct = self._ctypes
        addr = self._addr(_PROP_VIRTUAL_MAIN_VOLUME, _SCOPE_OUTPUT, _ELEMENT_MAIN)
        if not self._ahs_has_prop(device_id, ct.byref(addr)):
            return None
        out = ct.c_float(0.0)
        size = ct.c_uint32(ct.sizeof(out))
        status = self._ahs_get_data(
            device_id, ct.byref(addr), 0, None, ct.byref(size), ct.byref(out)
        )
        if status != 0 or size.value < ct.sizeof(out):
            return None
        val = float(out.value)
        return val if math.isfinite(val) else None


def _reset_cache() -> None:
    """Clear the cached CoreAudio CDLL wrapper (tests only)."""
    global _reader_loaded, _cached_reader
    with _reader_lock:
        _reader_loaded = False
        _cached_reader = None


def _load_ctypes_reader() -> _HalReader | None:
    """Lazily load and cache CoreAudio + optional AudioToolbox libraries."""
    with _reader_lock:
        if _reader_loaded:
            return _cached_reader
    return _load_ctypes_reader_slow()


def _load_ctypes_reader_slow() -> _HalReader | None:
    global _reader_loaded, _cached_reader
    import ctypes  # noqa: PLC0415 - lazy so non-macOS avoids ctypes startup cost
    import ctypes.util  # noqa: PLC0415

    reader: _HalReader | None = None
    try:
        audio_path = ctypes.util.find_library("CoreAudio")
        if audio_path:
            coreaudio = ctypes.CDLL(audio_path)
            audiotoolbox = None
            tb_path = ctypes.util.find_library("AudioToolbox")
            if tb_path:
                try:
                    audiotoolbox = ctypes.CDLL(tb_path)
                except OSError:
                    _log.debug(
                        "AudioToolbox library failed to load; falling back to CoreAudio volm",
                        exc_info=True,
                    )
            reader = _CtypesCoreAudioReader(coreaudio, audiotoolbox)
    except (OSError, AttributeError):
        _log.debug("CoreAudio library unavailable for wake output probe", exc_info=True)
        reader = None
    with _reader_lock:
        if not _reader_loaded:
            _cached_reader = reader
            _reader_loaded = True
        return _cached_reader


def _read_muted(hal: _HalReader, device_id: int) -> bool:
    """Return True only when the device explicitly reports output mute."""
    if hal.has_property(device_id, _PROP_MUTE, _SCOPE_OUTPUT, _ELEMENT_MAIN):
        main_mute = hal.get_u32(device_id, _PROP_MUTE, _SCOPE_OUTPUT, _ELEMENT_MAIN)
        if main_mute is not None:
            return main_mute != 0
    channels = [
        val
        for ch in (1, 2)
        if hal.has_property(device_id, _PROP_MUTE, _SCOPE_OUTPUT, ch)
        and (val := hal.get_u32(device_id, _PROP_MUTE, _SCOPE_OUTPUT, ch)) is not None
    ]
    return bool(channels) and all(v != 0 for v in channels)


def _read_volume(hal: _HalReader, device_id: int) -> float | None:
    """Read scalar output volume in [0, 1], or None for fixed-level devices (e.g. HDMI)."""
    virtual = hal.get_virtual_volume(device_id)
    if virtual is not None:
        return virtual
    if hal.has_property(device_id, _PROP_VOLUME_SCALAR, _SCOPE_OUTPUT, _ELEMENT_MAIN):
        main_vol = hal.get_f32(device_id, _PROP_VOLUME_SCALAR, _SCOPE_OUTPUT, _ELEMENT_MAIN)
        if main_vol is not None:
            return main_vol
    channels = [
        val
        for ch in (1, 2)
        if hal.has_property(device_id, _PROP_VOLUME_SCALAR, _SCOPE_OUTPUT, ch)
        and (val := hal.get_f32(device_id, _PROP_VOLUME_SCALAR, _SCOPE_OUTPUT, ch)) is not None
    ]
    return max(channels) if channels else None


def _is_headphone(
    hal: _HalReader, device_id: int, output_streams: tuple[int, ...], transport: str
) -> bool:
    """Identify headphones (wired jack or Bluetooth headset) that rarely leak to the mic."""
    terminals: set[str] = set()
    for stream_id in output_streams:
        raw_term = hal.get_u32(stream_id, _PROP_TERMINAL_TYPE, _SCOPE_GLOBAL)
        if raw_term:
            terminals.add(fourcc_text(raw_term))
    if _TERMINAL_HEADPHONES in terminals:
        return True
    if transport == _TRANSPORT_BUILTIN:
        if hal.has_property(device_id, _PROP_DATA_SOURCE, _SCOPE_OUTPUT):
            src = hal.get_u32(device_id, _PROP_DATA_SOURCE, _SCOPE_OUTPUT)
            if src:
                return fourcc_text(src) == _DATASOURCE_HEADPHONES
        if hal.has_property(device_id, _PROP_JACK_CONNECTED, _SCOPE_OUTPUT):
            jack = hal.get_u32(device_id, _PROP_JACK_CONNECTED, _SCOPE_OUTPUT)
            if jack:
                return True
    if transport in (_TRANSPORT_BLUETOOTH, _TRANSPORT_BLUETOOTH_LE):
        return _TERMINAL_SPEAKER not in terminals
    return False


def _read_status_from_hal(hal: _HalReader) -> MacOutputStatus | None:
    """Assemble ``MacOutputStatus`` from a CoreAudio HAL reader."""
    device_id = hal.get_u32(_SYSTEM_OBJECT, _PROP_DEFAULT_OUTPUT, _SCOPE_GLOBAL)
    if device_id is None or device_id == _OBJECT_UNKNOWN:
        return None
    if hal.has_property(device_id, _PROP_DEVICE_ALIVE, _SCOPE_GLOBAL):
        alive = hal.get_u32(device_id, _PROP_DEVICE_ALIVE, _SCOPE_GLOBAL)
        if alive == 0:
            return None
    output_streams = hal.get_u32_array(device_id, _PROP_STREAMS, _SCOPE_OUTPUT)
    if not output_streams:
        return None
    # kAudioDevicePropertyDeviceIsRunningSomewhere is device-global; directional
    # output scope returns 0 / not-running on macOS.
    running_raw = hal.get_u32(device_id, _PROP_RUNNING_SOMEWHERE, _SCOPE_GLOBAL)
    if running_raw is None:
        return None
    default_input_id = hal.get_u32(_SYSTEM_OBJECT, _PROP_DEFAULT_INPUT, _SCOPE_GLOBAL)
    duplex_with_input = default_input_id is not None and default_input_id == device_id
    tran_raw = hal.get_u32(device_id, _PROP_TRANSPORT_TYPE, _SCOPE_GLOBAL)
    transport = fourcc_text(tran_raw) if tran_raw else ""
    muted = _read_muted(hal, device_id)
    volume = _read_volume(hal, device_id)
    headphone = _is_headphone(hal, device_id, output_streams, transport)
    return MacOutputStatus(
        running=running_raw != 0,
        muted=muted,
        volume=volume,
        transport=transport,
        headphone=headphone,
        duplex_with_input=duplex_with_input,
    )


def read_macos_output_status(reader: _HalReader | None = None) -> MacOutputStatus | None:
    """Read macOS default output metadata, returning None off macOS or on failure."""
    if reader is None and sys.platform != "darwin":
        return None
    try:
        hal = reader if reader is not None else _load_ctypes_reader()
        if hal is None:
            return None
        return _read_status_from_hal(hal)
    except Exception:  # broad-except: native CoreAudio ctypes boundary must fail open
        _log.debug("macOS CoreAudio output status probe failed", exc_info=True)
        return None


def macos_output_active() -> bool:
    """Return True when macOS default speakers are likely emitting audible playback."""
    return output_likely_audible(read_macos_output_status())


__all__ = [
    "MacOutputStatus",
    "fourcc",
    "fourcc_text",
    "macos_output_active",
    "output_likely_audible",
    "read_macos_output_status",
]
