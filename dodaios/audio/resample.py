"""Pure-NumPy anti-aliased windowed-sinc resampler for int16 PCM audio.

Replaces ``scipy.signal.resample_poly`` on the desktop playback path so
``DodaiosApp.exe`` never loads ``scipy`` or its duplicate OpenBLAS DLL
(~60-100 MB RSS + ~20 MB native DLL), while delivering >85 dB stopband
attenuation, zero phase distortion, and sub-millisecond 24 kHz -> 48 kHz
upsampling.
"""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np
from numpy.typing import NDArray

# 12 sinc lobes per side paired with a 4-term Blackman-Harris window yields
# ~92 dB sidelobe suppression (at the 16-bit PCM quantization floor).
_HALF_LOBES = 12
_MAX_HALF_WIDTH = 256
_MAX_EXACT_PHASES = 512
_QUANTIZED_PHASES = 512
_DOWNSAMPLE_CUTOFF_SCALE = 0.90
_CHUNK_OUT_FAST = 32_768
_CHUNK_OUT_GENERAL = 8_192


def _blackman_harris(x_norm: NDArray[np.float64]) -> NDArray[np.float64]:
    """Evaluate the 4-term Blackman-Harris window for normalized offsets in [-1, 1]."""
    u = np.pi * (x_norm + 1.0)
    window = (
        0.35875
        - 0.48829 * np.cos(u)
        + 0.14128 * np.cos(2.0 * u)
        - 0.01168 * np.cos(3.0 * u)
    )
    return np.where(np.abs(x_norm) <= 1.0, window, 0.0)


@lru_cache(maxsize=32)
def _polyphase_kernels(up: int, down: int) -> tuple[NDArray[np.float32], int]:
    """Precompute unit-DC-gain windowed-sinc kernels for rational rate ``up / down``."""
    ratio = up / down
    cutoff = 1.0 if up >= down else _DOWNSAMPLE_CUTOFF_SCALE * ratio
    half_w = (
        _HALF_LOBES
        if up >= down
        else min(_MAX_HALF_WIDTH, int(math.ceil(_HALF_LOBES / ratio)))
    )
    offsets = np.arange(-half_w + 1, half_w + 1, dtype=np.float64)
    fracs = np.arange(up, dtype=np.float64) / up
    dt = offsets[None, :] - fracs[:, None]
    kernels = np.sinc(cutoff * dt) * _blackman_harris(dt / half_w)
    sums = kernels.sum(axis=1, keepdims=True)
    np.divide(kernels, sums, out=kernels, where=sums != 0.0)
    return np.ascontiguousarray(kernels, dtype=np.float32), half_w


@lru_cache(maxsize=16)
def _decimation_kernel(down: int) -> tuple[NDArray[np.float32], int]:
    """Precompute a symmetric odd-length low-pass FIR kernel for integer decimation."""
    cutoff = _DOWNSAMPLE_CUTOFF_SCALE / down
    half_w = min(_MAX_HALF_WIDTH, _HALF_LOBES * down)
    offsets = np.arange(-half_w, half_w + 1, dtype=np.float64)
    kernel = np.sinc(cutoff * offsets) * _blackman_harris(offsets / half_w)
    total = float(kernel.sum())
    if total != 0.0:
        kernel /= total
    return np.ascontiguousarray(kernel, dtype=np.float32), half_w


@lru_cache(maxsize=16)
def _quantized_kernels(cutoff_key: int, half_w: int) -> NDArray[np.float32]:
    """Precompute a ``_QUANTIZED_PHASES + 1`` phase table for arbitrary ratios."""
    cutoff = cutoff_key / 1_000_000.0
    offsets = np.arange(-half_w + 1, half_w + 1, dtype=np.float64)
    fracs = np.arange(_QUANTIZED_PHASES + 1, dtype=np.float64) / _QUANTIZED_PHASES
    dt = offsets[None, :] - fracs[:, None]
    kernels = np.sinc(cutoff * dt) * _blackman_harris(dt / half_w)
    sums = kernels.sum(axis=1, keepdims=True)
    np.divide(kernels, sums, out=kernels, where=sums != 0.0)
    return np.ascontiguousarray(kernels, dtype=np.float32)


def _extract_window_f32(arr_2d: NDArray[np.int16], lo: int, hi: int) -> NDArray[np.float32]:
    """Slice ``arr_2d[lo:hi]`` as float32 with edge-padding at global array bounds.

    Across internal chunk boundaries ``lo >= 0`` and ``hi <= n_in``, so real
    neighboring samples are read with zero padding and chunked processing stays
    bit-for-bit identical to single-pass processing.
    """
    n_in = arr_2d.shape[0]
    pad_left = max(0, -lo)
    pad_right = max(0, hi - n_in)
    core = arr_2d[max(0, lo) : min(n_in, hi)].astype(np.float32)
    if pad_left or pad_right:
        return np.pad(core, ((pad_left, pad_right), (0, 0)), mode="edge")
    return core


def _float_to_int16(buf: NDArray[np.float32]) -> NDArray[np.int16]:
    """Round and saturate float32 PCM samples into int16 bounds."""
    return np.clip(np.rint(buf), -32768.0, 32767.0).astype(np.int16)


def _resample_int_upsample(
    arr_2d: NDArray[np.int16],
    result: NDArray[np.int16],
    up: int,
) -> None:
    """Fast integer upsampling path (e.g. 24 kHz -> 48 kHz, 16 kHz -> 48 kHz)."""
    n_in, n_ch = arr_2d.shape
    n_out = result.shape[0]
    kernels, half_w = _polyphase_kernels(up, 1)
    pad_left = half_w - 1
    chunk_in = max(1, _CHUNK_OUT_FAST // up)

    for in_start in range(0, n_in, chunk_in):
        out_start = in_start * up
        if out_start >= n_out:
            break
        out_end = min(n_out, (in_start + chunk_in) * up)
        in_end = min(n_in, (out_end - 1) // up + 1)
        win = _extract_window_f32(arr_2d, in_start - pad_left, in_end + half_w)
        buf = np.empty((out_end - out_start, n_ch), dtype=np.float32)
        for phase in range(up):
            n_phase = len(buf[phase::up])
            if n_phase == 0:
                continue
            if phase == 0:
                buf[0::up] = arr_2d[in_start : in_start + n_phase]
            else:
                k_rev = kernels[phase][::-1]
                for ch in range(n_ch):
                    buf[phase::up, ch] = np.convolve(win[:, ch], k_rev, mode="valid")[:n_phase]
        result[out_start:out_end] = _float_to_int16(buf)


def _resample_int_downsample(
    arr_2d: NDArray[np.int16],
    result: NDArray[np.int16],
    down: int,
) -> None:
    """Fast anti-aliased integer decimation path (e.g. 48 kHz -> 16 kHz)."""
    n_ch = arr_2d.shape[1]
    n_out = result.shape[0]
    kernel, half_w = _decimation_kernel(down)
    n_taps = kernel.size

    for out_start in range(0, n_out, _CHUNK_OUT_FAST):
        out_end = min(n_out, out_start + _CHUNK_OUT_FAST)
        in_first = out_start * down
        in_last = (out_end - 1) * down
        win = _extract_window_f32(arr_2d, in_first - half_w, in_last + half_w + 1)
        buf = np.empty((out_end - out_start, n_ch), dtype=np.float32)
        for ch in range(n_ch):
            views = np.lib.stride_tricks.sliding_window_view(win[:, ch], n_taps)[::down]
            buf[:, ch] = views @ kernel
        result[out_start:out_end] = _float_to_int16(buf)


def _resample_rational(
    arr_2d: NDArray[np.int16],
    result: NDArray[np.int16],
    up: int,
    down: int,
) -> None:
    """Exact polyphase resampling for rational ratios with ``up <= _MAX_EXACT_PHASES``."""
    n_ch = arr_2d.shape[1]
    n_out = result.shape[0]
    kernels, half_w = _polyphase_kernels(up, down)
    n_taps = kernels.shape[1]
    pad_left = half_w - 1
    tap_offsets = np.arange(n_taps, dtype=np.int64)[None, :]

    for out_start in range(0, n_out, _CHUNK_OUT_GENERAL):
        out_end = min(n_out, out_start + _CHUNK_OUT_GENERAL)
        m = np.arange(out_start, out_end, dtype=np.int64)
        prod = m * down
        base = prod // up
        phase = prod % up
        b0 = int(base[0])
        b1 = int(base[-1])
        win = _extract_window_f32(arr_2d, b0 - pad_left, b1 + half_w + 1)
        idx = (base - b0)[:, None] + tap_offsets
        k = kernels[phase]
        buf = np.empty((out_end - out_start, n_ch), dtype=np.float32)
        for ch in range(n_ch):
            buf[:, ch] = np.einsum("ij,ij->i", win[idx, ch], k)
        result[out_start:out_end] = _float_to_int16(buf)


def _resample_arbitrary(
    arr_2d: NDArray[np.int16],
    result: NDArray[np.int16],
    src_rate: int,
    dst_rate: int,
) -> None:
    """Interpolated polyphase resampling for arbitrary high-denominator rate ratios."""
    n_in, n_ch = arr_2d.shape
    n_out = result.shape[0]
    ratio = dst_rate / src_rate
    cutoff = 1.0 if dst_rate >= src_rate else _DOWNSAMPLE_CUTOFF_SCALE * ratio
    half_w = (
        _HALF_LOBES
        if dst_rate >= src_rate
        else min(_MAX_HALF_WIDTH, int(math.ceil(_HALF_LOBES / ratio)))
    )
    kernels = _quantized_kernels(round(cutoff * 1_000_000.0), half_w)
    n_taps = kernels.shape[1]
    pad_left = half_w - 1
    tap_offsets = np.arange(n_taps, dtype=np.int64)[None, :]
    step = src_rate / dst_rate
    max_pos = float(n_in - 1)

    for out_start in range(0, n_out, _CHUNK_OUT_GENERAL):
        out_end = min(n_out, out_start + _CHUNK_OUT_GENERAL)
        pos = np.minimum(np.arange(out_start, out_end, dtype=np.float64) * step, max_pos)
        base = np.floor(pos).astype(np.int64)
        frac = pos - base
        p_f = frac * _QUANTIZED_PHASES
        p0 = np.minimum(np.floor(p_f).astype(np.int64), _QUANTIZED_PHASES - 1)
        alpha = (p_f - p0).astype(np.float32)[:, None]
        k = kernels[p0] * (1.0 - alpha) + kernels[p0 + 1] * alpha
        b0 = int(base[0])
        b1 = int(base[-1])
        win = _extract_window_f32(arr_2d, b0 - pad_left, b1 + half_w + 1)
        idx = (base - b0)[:, None] + tap_offsets
        buf = np.empty((out_end - out_start, n_ch), dtype=np.float32)
        for ch in range(n_ch):
            buf[:, ch] = np.einsum("ij,ij->i", win[idx, ch], k)
        result[out_start:out_end] = _float_to_int16(buf)


def resample_int16(arr: np.ndarray, src_rate: int, dst_rate: int) -> NDArray[np.int16]:
    """Resample mono ``(N,)`` or multi-channel ``(N, C)`` int16 PCM audio.

    Uses a pure-NumPy Blackman-Harris windowed-sinc polyphase FIR kernel with
    anti-aliasing low-pass filtering on downsampling and bounded chunk memory.
    """
    if src_rate <= 0 or dst_rate <= 0:
        raise ValueError(f"Sample rates must be positive (got {src_rate} -> {dst_rate})")

    samples = np.asarray(arr)
    if samples.ndim not in (1, 2):
        raise ValueError(f"Expected 1D or 2D PCM array, got shape {samples.shape}")

    if src_rate == dst_rate:
        if samples.dtype == np.int16:
            return samples
        return np.clip(np.rint(samples), -32768, 32767).astype(np.int16)

    n_in = samples.shape[0]
    if samples.size == 0 or n_in == 0:
        return np.empty(samples.shape, dtype=np.int16)

    n_out = max(1, round(n_in * dst_rate / src_rate))
    pcm = (
        samples
        if samples.dtype == np.int16
        else np.clip(np.rint(samples), -32768, 32767).astype(np.int16)
    )
    if n_in == 1:
        return np.repeat(pcm, n_out, axis=0)

    is_1d = pcm.ndim == 1
    arr_2d = pcm[:, None] if is_1d else pcm
    result = np.empty((n_out, arr_2d.shape[1]), dtype=np.int16)

    g = math.gcd(src_rate, dst_rate)
    up = dst_rate // g
    down = src_rate // g

    if down == 1 and up <= 8:
        _resample_int_upsample(arr_2d, result, up)
    elif up == 1 and down <= 16:
        _resample_int_downsample(arr_2d, result, down)
    elif up <= _MAX_EXACT_PHASES:
        _resample_rational(arr_2d, result, up, down)
    else:
        _resample_arbitrary(arr_2d, result, src_rate, dst_rate)

    return result[:, 0] if is_1d else result


__all__ = ["resample_int16"]
