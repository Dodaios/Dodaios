"""Unit tests for the read-only macOS CoreAudio output-activity probe."""

from __future__ import annotations

import ctypes
import math
import sys
import threading
from types import SimpleNamespace

import pytest

from dodaios.plugins.wake import macos_output
from dodaios.plugins.wake.macos_output import (
    MacOutputStatus,
    _CtypesCoreAudioReader,
    fourcc,
    fourcc_text,
    macos_output_active,
    output_likely_audible,
    read_macos_output_status,
)


class _FakeHal:
    """In-memory CoreAudio property table for deterministic cross-OS tests."""

    def __init__(
        self,
        *,
        u32: dict[tuple[int, str, str, int], int] | None = None,
        arrays: dict[tuple[int, str, str, int], tuple[int, ...]] | None = None,
        f32: dict[tuple[int, str, str, int], float] | None = None,
        virtual_volume: dict[int, float] | None = None,
    ) -> None:
        self._u32 = dict(u32 or {})
        self._arrays = dict(arrays or {})
        self._f32 = dict(f32 or {})
        self._virtual_volume = dict(virtual_volume or {})
        self.calls: list[tuple[str, int, str, str, int]] = []

    def has_property(self, obj_id: int, selector: str, scope: str, element: int = 0) -> bool:
        key = (obj_id, selector, scope, element)
        self.calls.append(("has", obj_id, selector, scope, element))
        return key in self._u32 or key in self._f32 or key in self._arrays

    def get_u32(self, obj_id: int, selector: str, scope: str, element: int = 0) -> int | None:
        self.calls.append(("u32", obj_id, selector, scope, element))
        return self._u32.get((obj_id, selector, scope, element))

    def get_u32_array(
        self, obj_id: int, selector: str, scope: str, element: int = 0
    ) -> tuple[int, ...] | None:
        self.calls.append(("arr", obj_id, selector, scope, element))
        return self._arrays.get((obj_id, selector, scope, element))

    def get_f32(self, obj_id: int, selector: str, scope: str, element: int = 0) -> float | None:
        self.calls.append(("f32", obj_id, selector, scope, element))
        return self._f32.get((obj_id, selector, scope, element))

    def get_virtual_volume(self, device_id: int) -> float | None:
        self.calls.append(("vmvc", device_id, "vmvc", "outp", 0))
        return self._virtual_volume.get(device_id)


def _builtin_speakers_hal(
    *,
    running: int = 1,
    muted: int | None = 0,
    vmvc: float | None = 0.5,
    volm: float | None = None,
    transport: str = "bltn",
    data_source: str | None = "ispk",
    jack: int | None = 0,
    terminal: str | None = "spkr",
    input_device: int = 50,
    output_device: int = 40,
    alive: int = 1,
) -> _FakeHal:
    u32: dict[tuple[int, str, str, int], int] = {
        (1, "dOut", "glob", 0): output_device,
        (1, "dIn ", "glob", 0): input_device,
        (output_device, "livn", "glob", 0): alive,
        (output_device, "gone", "glob", 0): running,
        (output_device, "tran", "glob", 0): fourcc(transport) if transport else 0,
    }
    if muted is not None:
        u32[(output_device, "mute", "outp", 0)] = muted
    if data_source is not None:
        u32[(output_device, "ssrc", "outp", 0)] = fourcc(data_source)
    if jack is not None:
        u32[(output_device, "jack", "outp", 0)] = jack
    if terminal is not None:
        u32[(90, "term", "glob", 0)] = fourcc(terminal)
    f32: dict[tuple[int, str, str, int], float] = {}
    if volm is not None:
        f32[(output_device, "volm", "outp", 0)] = volm
    virtual_volume = {output_device: vmvc} if vmvc is not None else {}
    return _FakeHal(
        u32=u32,
        arrays={(output_device, "stm#", "outp", 0): (90,)},
        f32=f32,
        virtual_volume=virtual_volume,
    )


def test_fourcc_roundtrip_and_validation() -> None:
    assert fourcc("gone") == 0x676F6E65
    assert fourcc_text(fourcc("dOut")) == "dOut"
    assert fourcc_text(fourcc("dIn ")) == "dIn "
    with pytest.raises(ValueError):
        fourcc("bad")


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (None, False),
        (MacOutputStatus(True, False, 0.5, "bltn", False, False), True),
        (MacOutputStatus(True, False, None, "hdmi", False, False), True),
        (MacOutputStatus(False, False, 0.8, "bltn", False, False), False),
        (MacOutputStatus(True, True, 0.8, "bltn", False, False), False),
        (MacOutputStatus(True, False, 0.0, "bltn", False, False), False),
        (MacOutputStatus(True, False, -0.1, "bltn", False, False), False),
        (MacOutputStatus(True, False, 0.001, "bltn", False, False), False),
        (MacOutputStatus(True, False, 0.01, "bltn", False, False), True),
        (MacOutputStatus(True, False, math.nan, "bltn", False, False), True),
        (MacOutputStatus(True, False, 0.8, "bltn", True, False), False),
        (MacOutputStatus(True, False, 0.8, "usb ", False, True), False),
        (MacOutputStatus(True, False, 0.8, "virt", False, False), False),
    ],
)
def test_output_likely_audible_truth_table(
    status: MacOutputStatus | None, expected: bool
) -> None:
    assert output_likely_audible(status) is expected


def test_builtin_speakers_playing_queries_global_scope_for_running() -> None:
    hal = _builtin_speakers_hal(running=1, muted=0, vmvc=0.6)
    status = read_macos_output_status(reader=hal)
    assert status == MacOutputStatus(
        running=True,
        muted=False,
        volume=0.6,
        transport="bltn",
        headphone=False,
        duplex_with_input=False,
    )
    assert output_likely_audible(status) is True
    assert ("u32", 40, "gone", "glob", 0) in hal.calls
    assert all(
        not (sel == "gone" and scope == "outp") for _, _, sel, scope, _ in hal.calls
    )


def test_wired_and_bluetooth_headphones_are_excluded_from_speaker_guard() -> None:
    intel_jack = read_macos_output_status(
        reader=_builtin_speakers_hal(data_source="hdpn", jack=0, terminal="spkr")
    )
    assert intel_jack is not None and intel_jack.headphone is True
    assert output_likely_audible(intel_jack) is False

    # Explicit internal-speaker data source ('ispk') must win even if jack reports 1.
    explicit_speakers = read_macos_output_status(
        reader=_builtin_speakers_hal(data_source="ispk", jack=1, terminal="spkr")
    )
    assert explicit_speakers is not None and explicit_speakers.headphone is False
    assert output_likely_audible(explicit_speakers) is True

    jack_sense = read_macos_output_status(
        reader=_builtin_speakers_hal(data_source=None, jack=1, terminal=None)
    )
    assert jack_sense is not None and jack_sense.headphone is True
    assert output_likely_audible(jack_sense) is False

    apple_silicon_hp = read_macos_output_status(
        reader=_builtin_speakers_hal(data_source=None, jack=0, terminal="hdph")
    )
    assert apple_silicon_hp is not None and apple_silicon_hp.headphone is True
    assert output_likely_audible(apple_silicon_hp) is False

    airpods = read_macos_output_status(
        reader=_builtin_speakers_hal(transport="blue", data_source=None, jack=None, terminal=None)
    )
    assert airpods is not None and airpods.headphone is True
    assert output_likely_audible(airpods) is False

    bt_le = read_macos_output_status(
        reader=_builtin_speakers_hal(transport="blea", data_source=None, jack=None, terminal=None)
    )
    assert bt_le is not None and bt_le.headphone is True
    assert output_likely_audible(bt_le) is False

    bt_speaker = read_macos_output_status(
        reader=_builtin_speakers_hal(
            transport="blue", data_source=None, jack=None, terminal="spkr"
        )
    )
    assert bt_speaker is not None and bt_speaker.headphone is False
    assert output_likely_audible(bt_speaker) is True


def test_hdmi_without_mute_or_volume_remains_audible() -> None:
    hal = _builtin_speakers_hal(
        muted=None,
        vmvc=None,
        volm=None,
        transport="hdmi",
        data_source=None,
        jack=None,
        terminal="hdmi",
    )
    status = read_macos_output_status(reader=hal)
    assert status == MacOutputStatus(
        running=True,
        muted=False,
        volume=None,
        transport="hdmi",
        headphone=False,
        duplex_with_input=False,
    )
    assert output_likely_audible(status) is True


def test_channel_fallbacks_for_mute_and_volume() -> None:
    hal = _FakeHal(
        u32={
            (1, "dOut", "glob", 0): 40,
            (1, "dIn ", "glob", 0): 50,
            (40, "gone", "glob", 0): 1,
            (40, "tran", "glob", 0): fourcc("usb "),
            (40, "mute", "outp", 1): 1,
            (40, "mute", "outp", 2): 0,
        },
        arrays={(40, "stm#", "outp", 0): (90,)},
        f32={
            (40, "volm", "outp", 1): 0.0,
            (40, "volm", "outp", 2): 0.35,
        },
    )
    status = read_macos_output_status(reader=hal)
    assert status is not None
    assert status.muted is False
    assert status.volume == pytest.approx(0.35)
    assert output_likely_audible(status) is True

    # Both stereo channels muted -> output is muted.
    hal._u32[(40, "mute", "outp", 2)] = 1
    muted_status = read_macos_output_status(reader=hal)
    assert muted_status is not None and muted_status.muted is True
    assert output_likely_audible(muted_status) is False

    # Main element volm preferred over channels when vmvc is absent.
    hal._u32[(40, "mute", "outp", 1)] = 0
    hal._u32[(40, "mute", "outp", 2)] = 0
    hal._f32[(40, "volm", "outp", 0)] = 0.0
    zero_status = read_macos_output_status(reader=hal)
    assert zero_status is not None and zero_status.volume == 0.0
    assert output_likely_audible(zero_status) is False


def test_duplex_self_trigger_and_virtual_device_do_not_block_wake() -> None:
    duplex = read_macos_output_status(
        reader=_builtin_speakers_hal(transport="usb ", output_device=77, input_device=77)
    )
    assert duplex is not None and duplex.duplex_with_input is True
    assert output_likely_audible(duplex) is False

    virtual = read_macos_output_status(
        reader=_builtin_speakers_hal(transport="virt", data_source=None, jack=None, terminal=None)
    )
    assert virtual is not None and virtual.transport == "virt"
    assert output_likely_audible(virtual) is False


def test_headless_dead_no_streams_or_error_fails_open() -> None:
    # No default output device (kAudioObjectUnknown = 0).
    assert read_macos_output_status(reader=_FakeHal(u32={(1, "dOut", "glob", 0): 0})) is None
    # Dead device.
    assert read_macos_output_status(reader=_builtin_speakers_hal(alive=0)) is None
    # Device with zero output streams.
    no_streams = _builtin_speakers_hal()
    no_streams._arrays[(40, "stm#", "outp", 0)] = ()
    assert read_macos_output_status(reader=no_streams) is None
    # Missing running property.
    no_running = _builtin_speakers_hal()
    del no_running._u32[(40, "gone", "glob", 0)]
    assert read_macos_output_status(reader=no_running) is None

    class _BrokenHal(_FakeHal):
        def get_u32(
            self, obj_id: int, selector: str, scope: str, element: int = 0
        ) -> int | None:
            raise OSError("CoreAudio IPC interrupted")

    assert read_macos_output_status(reader=_BrokenHal()) is None


def test_non_darwin_returns_inactive_without_loading_coreaudio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = False

    def _fail_load() -> None:
        nonlocal called
        called = True
        raise AssertionError("Should not load CoreAudio off macOS")

    monkeypatch.setattr(macos_output.sys, "platform", "linux")
    monkeypatch.setattr(macos_output, "_load_ctypes_reader", _fail_load)
    assert read_macos_output_status() is None
    assert macos_output_active() is False
    assert called is False


def test_ctypes_reader_packs_addresses_handles_errors_and_audiotoolbox_fallback() -> None:
    u32_table: dict[tuple[int, int, int, int], int] = {
        (1, fourcc("dOut"), fourcc("glob"), 0): 42,
        (1, fourcc("dIn "), fourcc("glob"), 0): 55,
        (42, fourcc("gone"), fourcc("glob"), 0): 1,
        (42, fourcc("tran"), fourcc("glob"), 0): fourcc("bltn"),
        (99, fourcc("term"), fourcc("glob"), 0): fourcc("spkr"),
    }
    arr_table: dict[tuple[int, int, int, int], tuple[int, ...]] = {
        (42, fourcc("stm#"), fourcc("outp"), 0): (99,),
    }
    f32_table: dict[tuple[int, int, int, int], float] = {
        (42, fourcc("volm"), fourcc("outp"), 0): 0.42,
    }
    ahs_table: dict[tuple[int, int, int, int], float] = {
        (42, fourcc("vmvc"), fourcc("outp"), 0): 0.75,
    }

    def _unpack_addr(addr_ref: object) -> tuple[int, int, int]:
        addr = addr_ref._obj  # type: ignore[attr-defined]
        return (int(addr.mSelector), int(addr.mScope), int(addr.mElement))

    def _has_prop(obj_id: int, addr_ref: object) -> int:
        key = (obj_id, *_unpack_addr(addr_ref))
        return 1 if (key in u32_table or key in arr_table or key in f32_table) else 0

    def _get_size(
        obj_id: int, addr_ref: object, _qsize: int, _q: object, out_size_ref: object
    ) -> int:
        key = (obj_id, *_unpack_addr(addr_ref))
        if key not in arr_table:
            return -50
        out_size_ref._obj.value = len(arr_table[key]) * ctypes.sizeof(ctypes.c_uint32)  # type: ignore[attr-defined]
        return 0

    def _get_data(
        obj_id: int,
        addr_ref: object,
        _qsize: int,
        _q: object,
        io_size_ref: object,
        out_buf: object,
    ) -> int:
        key = (obj_id, *_unpack_addr(addr_ref))
        if key in u32_table:
            out_buf._obj.value = u32_table[key]  # type: ignore[attr-defined]
            io_size_ref._obj.value = ctypes.sizeof(ctypes.c_uint32)  # type: ignore[attr-defined]
            return 0
        if key in f32_table:
            out_buf._obj.value = f32_table[key]  # type: ignore[attr-defined]
            io_size_ref._obj.value = ctypes.sizeof(ctypes.c_float)  # type: ignore[attr-defined]
            return 0
        if key in arr_table:
            values = arr_table[key]
            for i, val in enumerate(values):
                out_buf[i] = val  # type: ignore[index]
            io_size_ref._obj.value = len(values) * ctypes.sizeof(ctypes.c_uint32)  # type: ignore[attr-defined]
            return 0
        return -50

    def _ahs_has(obj_id: int, addr_ref: object) -> int:
        return 1 if (obj_id, *_unpack_addr(addr_ref)) in ahs_table else 0

    def _ahs_get(
        obj_id: int,
        addr_ref: object,
        _qsize: int,
        _q: object,
        io_size_ref: object,
        out_buf: object,
    ) -> int:
        key = (obj_id, *_unpack_addr(addr_ref))
        if key not in ahs_table:
            return -50
        out_buf._obj.value = ahs_table[key]  # type: ignore[attr-defined]
        io_size_ref._obj.value = ctypes.sizeof(ctypes.c_float)  # type: ignore[attr-defined]
        return 0

    coreaudio = SimpleNamespace(
        AudioObjectHasProperty=_has_prop,
        AudioObjectGetPropertyDataSize=_get_size,
        AudioObjectGetPropertyData=_get_data,
    )
    audiotoolbox = SimpleNamespace(
        AudioHardwareServiceHasProperty=_ahs_has,
        AudioHardwareServiceGetPropertyData=_ahs_get,
    )

    reader = _CtypesCoreAudioReader(coreaudio, audiotoolbox)
    status = read_macos_output_status(reader=reader)
    assert status is not None
    assert status.running is True
    assert status.muted is False
    assert status.volume == pytest.approx(0.75)
    assert status.transport == "bltn"
    assert status.headphone is False
    assert status.duplex_with_input is False

    # NaN volume from AudioToolbox falls back cleanly to CoreAudio volm.
    ahs_table[(42, fourcc("vmvc"), fourcc("outp"), 0)] = math.nan
    fallback_status = read_macos_output_status(reader=reader)
    assert fallback_status is not None
    assert fallback_status.volume == pytest.approx(0.42)

    # Without AudioToolbox, CoreAudio volm is still read cleanly, and re-wrapping
    # shares the same cached _Address class so earlier instances stay valid.
    no_tb_reader = _CtypesCoreAudioReader(coreaudio, None)
    assert no_tb_reader._addr_cls is reader._addr_cls
    no_tb_status = read_macos_output_status(reader=no_tb_reader)
    assert no_tb_status is not None
    assert no_tb_status.volume == pytest.approx(0.42)
    assert read_macos_output_status(reader=reader) is not None


def test_ctypes_get_u32_array_clamps_io_size_and_caps_absurd_counts() -> None:
    seen_io_sizes: list[int] = []
    reported_size = 6  # Non-multiple of 4: count=1, sizeof(buf)=4, must pass io_size=4.

    def _has_prop(_obj_id: int, _addr_ref: object) -> int:
        return 1

    def _get_size(
        _obj_id: int, _addr_ref: object, _qsize: int, _q: object, out_size_ref: object
    ) -> int:
        out_size_ref._obj.value = reported_size  # type: ignore[attr-defined]
        return 0

    def _get_data(
        _obj_id: int,
        _addr_ref: object,
        _qsize: int,
        _q: object,
        io_size_ref: object,
        out_buf: object,
    ) -> int:
        seen_io_sizes.append(int(io_size_ref._obj.value))  # type: ignore[attr-defined]
        out_buf[0] = 99  # type: ignore[index]
        io_size_ref._obj.value = 4  # type: ignore[attr-defined]
        return 0

    coreaudio = SimpleNamespace(
        AudioObjectHasProperty=_has_prop,
        AudioObjectGetPropertyDataSize=_get_size,
        AudioObjectGetPropertyData=_get_data,
    )
    reader = _CtypesCoreAudioReader(coreaudio, None)
    assert reader.get_u32_array(42, "stm#", "outp") == (99,)
    assert seen_io_sizes == [4]

    # Absurd reported byte size (> 4096 uint32 entries) is rejected before allocation.
    reported_size = (macos_output._MAX_U32_ARRAY + 1) * 4
    assert reader.get_u32_array(42, "stm#", "outp") is None
    assert seen_io_sizes == [4]


def test_ctypes_argument_error_fails_open() -> None:
    class _ArgErrorHal(_FakeHal):
        def get_u32(
            self, obj_id: int, selector: str, scope: str, element: int = 0
        ) -> int | None:
            raise ctypes.ArgumentError("bad pointer type")

    assert read_macos_output_status(reader=_ArgErrorHal()) is None


def test_usb_audio_class_terminal_codes_classify_headphones_vs_speakers() -> None:
    for usb_hp in (0x0302, 0x0401, 0x0402, fourcc("rspk")):
        hal = _builtin_speakers_hal(
            transport="usb ", data_source=None, jack=None, terminal=None
        )
        hal._u32[(90, "term", "glob", 0)] = usb_hp
        status = read_macos_output_status(reader=hal)
        assert status is not None and status.headphone is True, hex(usb_hp)
        assert output_likely_audible(status) is False, hex(usb_hp)

    for usb_spkr in (0x0301, 0x0304, 0x0305, 0x0306, 0x0307, 0x0403, 0x0404, 0x0405):
        hal = _builtin_speakers_hal(
            transport="usb ", data_source=None, jack=None, terminal=None
        )
        hal._u32[(90, "term", "glob", 0)] = usb_spkr
        status = read_macos_output_status(reader=hal)
        assert status is not None and status.headphone is False, hex(usb_spkr)
        assert output_likely_audible(status) is True, hex(usb_spkr)

    bt_usb_speaker = _builtin_speakers_hal(
        transport="blue", data_source=None, jack=None, terminal=None
    )
    bt_usb_speaker._u32[(90, "term", "glob", 0)] = 0x0301
    bt_status = read_macos_output_status(reader=bt_usb_speaker)
    assert bt_status is not None and bt_status.headphone is False
    assert output_likely_audible(bt_status) is True


def test_multi_output_device_with_speakers_and_headphones_stays_guarded_and_caps_streams() -> None:
    # Multi-Output ('grup') routing simultaneously to headphones + speakers must stay guarded.
    for stream_terms in (
        (fourcc("hdph"), fourcc("spkr")),
        (fourcc("spkr"), fourcc("hdph")),
        (0x0302, 0x0301),
    ):
        hal = _FakeHal(
            u32={
                (1, "dOut", "glob", 0): 40,
                (1, "dIn ", "glob", 0): 50,
                (40, "gone", "glob", 0): 1,
                (40, "tran", "glob", 0): fourcc("grup"),
                (90, "term", "glob", 0): stream_terms[0],
                (91, "term", "glob", 0): stream_terms[1],
            },
            arrays={(40, "stm#", "outp", 0): (90, 91)},
            virtual_volume={40: 0.5},
        )
        status = read_macos_output_status(reader=hal)
        assert status is not None and status.headphone is False
        assert output_likely_audible(status) is True
        if stream_terms[0] == fourcc("spkr"):
            # Short-circuits once a speaker terminal is found.
            assert ("u32", 91, "term", "glob", 0) not in hal.calls

    # Adversarial device with > _MAX_INSPECTED_STREAMS output streams is capped at 64 IPC queries.
    many_streams = tuple(range(1000, 1100))
    u32: dict[tuple[int, str, str, int], int] = {
        (1, "dOut", "glob", 0): 40,
        (1, "dIn ", "glob", 0): 50,
        (40, "gone", "glob", 0): 1,
        (40, "tran", "glob", 0): fourcc("usb "),
    }
    for sid in many_streams:
        u32[(sid, "term", "glob", 0)] = 0x0302
    capped_hal = _FakeHal(
        u32=u32,
        arrays={(40, "stm#", "outp", 0): many_streams},
        virtual_volume={40: 0.5},
    )
    capped_status = read_macos_output_status(reader=capped_hal)
    assert capped_status is not None and capped_status.headphone is True
    term_calls = [c for c in capped_hal.calls if c[0] == "u32" and c[2] == "term"]
    assert len(term_calls) == macos_output._MAX_INSPECTED_STREAMS


def test_duplex_in_process_capture_when_mic_differs_from_default_input() -> None:
    # Case 1: dOut != dIn, device has input streams AND this process is running IO (goin=1)
    # -> Dodaios's own mic is on this duplex device, so do not self-lock out.
    own_capture = _builtin_speakers_hal(
        transport="usb ",
        data_source=None,
        jack=None,
        terminal="spkr",
        output_device=40,
        input_device=50,
    )
    own_capture._arrays[(40, "stm#", "inpt", 0)] = (91,)
    own_capture._u32[(40, "goin", "glob", 0)] = 1
    own_status = read_macos_output_status(reader=own_capture)
    assert own_status is not None and own_status.duplex_with_input is True
    assert output_likely_audible(own_status) is False

    # Case 2: dOut != dIn, device has input streams, goin=0 -> external app playing on duplex
    # device while Dodaios captures from another mic; speaker guard must stay active.
    external_playback = _builtin_speakers_hal(
        transport="usb ",
        data_source=None,
        jack=None,
        terminal="spkr",
        output_device=40,
        input_device=50,
    )
    external_playback._arrays[(40, "stm#", "inpt", 0)] = (91,)
    external_playback._u32[(40, "goin", "glob", 0)] = 0
    ext_status = read_macos_output_status(reader=external_playback)
    assert ext_status is not None and ext_status.duplex_with_input is False
    assert output_likely_audible(ext_status) is True

    # Case 3: Output-only device (no input streams) with goin=1 stays guarded.
    output_only = _builtin_speakers_hal(
        transport="bltn", output_device=40, input_device=50
    )
    output_only._arrays[(40, "stm#", "inpt", 0)] = ()
    output_only._u32[(40, "goin", "glob", 0)] = 1
    out_only_status = read_macos_output_status(reader=output_only)
    assert out_only_status is not None and out_only_status.duplex_with_input is False
    assert output_likely_audible(out_only_status) is True


def test_multichannel_preferred_stereo_channels_for_mute_and_volume() -> None:
    hal = _FakeHal(
        u32={
            (1, "dOut", "glob", 0): 40,
            (1, "dIn ", "glob", 0): 50,
            (40, "gone", "glob", 0): 1,
            (40, "tran", "glob", 0): fourcc("usb "),
            (40, "mute", "outp", 1): 1,
            (40, "mute", "outp", 2): 1,
            (40, "mute", "outp", 3): 0,
            (40, "mute", "outp", 4): 0,
        },
        arrays={
            (40, "stm#", "outp", 0): (90,),
            (40, "dch2", "outp", 0): (3, 4),
        },
        f32={
            (40, "volm", "outp", 1): 0.0,
            (40, "volm", "outp", 2): 0.0,
            (40, "volm", "outp", 3): 0.45,
            (40, "volm", "outp", 4): 0.25,
        },
    )
    status = read_macos_output_status(reader=hal)
    assert status is not None
    assert status.muted is False
    assert status.volume == pytest.approx(0.45)
    assert output_likely_audible(status) is True

    # Muting the preferred stereo pair (3, 4) mutes the device even if channels 1-2 differ.
    hal._u32[(40, "mute", "outp", 3)] = 1
    hal._u32[(40, "mute", "outp", 4)] = 1
    muted_status = read_macos_output_status(reader=hal)
    assert muted_status is not None and muted_status.muted is True
    assert output_likely_audible(muted_status) is False

    # Invalid zero dch2 falls back cleanly to channels (1, 2).
    hal._arrays[(40, "dch2", "outp", 0)] = (0, 0)
    hal._u32[(40, "mute", "outp", 1)] = 0
    hal._u32[(40, "mute", "outp", 2)] = 0
    hal._f32[(40, "volm", "outp", 2)] = 0.6
    fallback_status = read_macos_output_status(reader=hal)
    assert fallback_status is not None
    assert fallback_status.muted is False
    assert fallback_status.volume == pytest.approx(0.6)


def test_ctypes_reader_prefers_coreaudio_direct_vmvc_with_audiotoolbox_fallback() -> None:
    f32_table: dict[tuple[int, int, int, int], float] = {
        (42, fourcc("vmvc"), fourcc("outp"), 0): 0.65,
    }
    ahs_table: dict[tuple[int, int, int, int], float] = {
        (42, fourcc("vmvc"), fourcc("outp"), 0): 0.25,
    }

    def _unpack_addr(addr_ref: object) -> tuple[int, int, int]:
        addr = addr_ref._obj  # type: ignore[attr-defined]
        return (int(addr.mSelector), int(addr.mScope), int(addr.mElement))

    def _has_prop(obj_id: int, addr_ref: object) -> int:
        return 1 if (obj_id, *_unpack_addr(addr_ref)) in f32_table else 0

    def _get_size(
        _obj_id: int, _addr_ref: object, _qsize: int, _q: object, _out_size_ref: object
    ) -> int:
        return -50

    def _get_data(
        obj_id: int,
        addr_ref: object,
        _qsize: int,
        _q: object,
        io_size_ref: object,
        out_buf: object,
    ) -> int:
        key = (obj_id, *_unpack_addr(addr_ref))
        if key not in f32_table:
            return -50
        out_buf._obj.value = f32_table[key]  # type: ignore[attr-defined]
        io_size_ref._obj.value = ctypes.sizeof(ctypes.c_float)  # type: ignore[attr-defined]
        return 0

    def _ahs_has(obj_id: int, addr_ref: object) -> int:
        return 1 if (obj_id, *_unpack_addr(addr_ref)) in ahs_table else 0

    def _ahs_get(
        obj_id: int,
        addr_ref: object,
        _qsize: int,
        _q: object,
        io_size_ref: object,
        out_buf: object,
    ) -> int:
        key = (obj_id, *_unpack_addr(addr_ref))
        if key not in ahs_table:
            return -50
        out_buf._obj.value = ahs_table[key]  # type: ignore[attr-defined]
        io_size_ref._obj.value = ctypes.sizeof(ctypes.c_float)  # type: ignore[attr-defined]
        return 0

    coreaudio = SimpleNamespace(
        AudioObjectHasProperty=_has_prop,
        AudioObjectGetPropertyDataSize=_get_size,
        AudioObjectGetPropertyData=_get_data,
    )
    audiotoolbox = SimpleNamespace(
        AudioHardwareServiceHasProperty=_ahs_has,
        AudioHardwareServiceGetPropertyData=_ahs_get,
    )

    # CoreAudio direct 'vmvc' works without AudioToolbox and takes precedence over it.
    assert _CtypesCoreAudioReader(coreaudio, None).get_virtual_volume(42) == pytest.approx(0.65)
    reader = _CtypesCoreAudioReader(coreaudio, audiotoolbox)
    assert reader.get_virtual_volume(42) == pytest.approx(0.65)

    # Non-finite or absent CoreAudio 'vmvc' falls back cleanly to AudioToolbox.
    f32_table[(42, fourcc("vmvc"), fourcc("outp"), 0)] = math.nan
    assert reader.get_virtual_volume(42) == pytest.approx(0.25)
    f32_table.clear()
    assert reader.get_virtual_volume(42) == pytest.approx(0.25)


def test_load_ctypes_reader_uses_canonical_system_frameworks_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ctypes.util

    def _forbid_find_library(name: str) -> str | None:
        raise AssertionError(f"find_library must never be called (got {name!r})")

    monkeypatch.setattr(ctypes.util, "find_library", _forbid_find_library)

    # Missing CoreAudio caches None after a single canonical CDLL attempt.
    seen_paths: list[str] = []

    def _missing_cdll(path: str) -> object:
        seen_paths.append(path)
        raise OSError("framework not found")

    macos_output._reset_cache()
    try:
        monkeypatch.setattr(ctypes, "CDLL", _missing_cdll)
        assert macos_output._load_ctypes_reader() is None
        assert macos_output._load_ctypes_reader() is None
        assert seen_paths == [macos_output._COREAUDIO_FRAMEWORK]
    finally:
        macos_output._reset_cache()

    # CoreAudio loaded while AudioToolbox fails still succeeds using canonical paths only.
    loaded_paths: list[str] = []

    def _fake_coreaudio() -> SimpleNamespace:
        return SimpleNamespace(
            AudioObjectHasProperty=lambda *_a: 0,
            AudioObjectGetPropertyDataSize=lambda *_a: -50,
            AudioObjectGetPropertyData=lambda *_a: -50,
        )

    def _partial_cdll(path: str) -> object:
        loaded_paths.append(path)
        assert path.startswith("/System/Library/Frameworks/")
        if path == macos_output._AUDIOTOOLBOX_FRAMEWORK:
            raise OSError("AudioToolbox unavailable")
        return _fake_coreaudio()

    macos_output._reset_cache()
    try:
        monkeypatch.setattr(ctypes, "CDLL", _partial_cdll)
        reader = macos_output._load_ctypes_reader()
        assert reader is not None
        assert loaded_paths == [
            macos_output._COREAUDIO_FRAMEWORK,
            macos_output._AUDIOTOOLBOX_FRAMEWORK,
        ]
    finally:
        macos_output._reset_cache()


def test_load_ctypes_reader_is_single_flight_and_deadlock_free(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cdll_calls: list[str] = []
    entered = threading.Event()
    release = threading.Event()

    def _slow_cdll(path: str) -> object:
        cdll_calls.append(path)
        if path == macos_output._COREAUDIO_FRAMEWORK:
            entered.set()
            release.wait(timeout=2.0)
            return SimpleNamespace(
                AudioObjectHasProperty=lambda *_a: 0,
                AudioObjectGetPropertyDataSize=lambda *_a: -50,
                AudioObjectGetPropertyData=lambda *_a: -50,
            )
        return SimpleNamespace(
            AudioHardwareServiceHasProperty=lambda *_a: 0,
            AudioHardwareServiceGetPropertyData=lambda *_a: -50,
        )

    macos_output._reset_cache()
    results: list[object] = []
    errors: list[BaseException] = []

    def _worker() -> None:
        try:
            results.append(macos_output._load_ctypes_reader())
        except BaseException as exc:  # pragma: no cover - surfaced via assertion below
            errors.append(exc)

    try:
        monkeypatch.setattr(ctypes, "CDLL", _slow_cdll)
        # Clear cached _address_cls too so _get_address_cls() runs inside _reader_lock.
        monkeypatch.setattr(macos_output, "_address_cls", None)
        t1 = threading.Thread(target=_worker)
        t2 = threading.Thread(target=_worker)
        t1.start()
        assert entered.wait(timeout=2.0)
        t2.start()
        release.set()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)
        assert not t1.is_alive() and not t2.is_alive()
        assert not errors
        assert len(results) == 2
        assert results[0] is not None and results[0] is results[1]
        assert cdll_calls == [
            macos_output._COREAUDIO_FRAMEWORK,
            macos_output._AUDIOTOOLBOX_FRAMEWORK,
        ]
    finally:
        macos_output._reset_cache()


@pytest.mark.skipif(sys.platform != "darwin", reason="CoreAudio exists on macOS only")
def test_on_macos_live_coreaudio_output_probe_runs_cleanly() -> None:
    """Exercise the real CoreAudio/AudioToolbox ctypes signatures on macOS CI."""
    macos_output._reset_cache()
    reader = macos_output._load_ctypes_reader()
    assert reader is not None
    assert reader.has_property(1, "dOut", "glob") is True
    assert reader.get_u32(1, "dOut", "glob") is not None
    status = read_macos_output_status()
    assert status is None or isinstance(status, MacOutputStatus)
    assert isinstance(macos_output_active(), bool)
