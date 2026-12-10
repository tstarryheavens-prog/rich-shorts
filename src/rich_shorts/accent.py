"""Accent-drop detector: find mid-phrase pitch drops in TTS narration that
should not fall (e.g. 電気だ↓い), map them to words, and support fix testing.

Detection: autocorrelation F0 (stdlib only), median-smoothed; a drop is a
voiced run >=80ms at <72% of the local (0.75s) median pitch. Final-sentence
lowering is expected, so drops near sentence ends are deprioritized in reports.
Fixes are applied at synthesis time via pronunciation overrides
(see scripts/fix_accents.py): replace the written form with a spoken form
(hiragana reading etc.), re-synthesize, and re-check.
"""
from __future__ import annotations

import math
import re
import struct
import subprocess
import wave
from pathlib import Path


def f0_track(wav: str | Path, sr_target: int = 22050):
    """(times, f0 list with None for unvoiced) via autocorrelation."""
    with wave.open(str(wav)) as w:
        sr = w.getframerate()
        data = w.readframes(w.getnframes())
        ch = w.getnchannels()
    samples = struct.unpack(f'<{len(data)//2}h', data)
    if ch > 1:
        samples = samples[::ch]
    if sr != sr_target:  # crude decimation is enough for pitch (range 80-400Hz)
        step = sr // sr_target
        samples = samples[::step]
        sr = sr_target
    win, hop = int(sr * 0.045), int(sr * 0.02)
    times, f0s = [], []
    for start in range(0, len(samples) - win, hop):
        seg = samples[start:start + win]
        rms = math.sqrt(sum(s * s for s in seg) / len(seg))
        t = start / sr
        if rms < 300:
            times.append(t); f0s.append(None); continue
        mean = sum(seg) / len(seg)
        seg = [s - mean for s in seg]
        best_p, best_v = None, -1.0
        for lag in range(int(sr / 400), int(sr / 80)):
            v = 0.0
            for i in range(len(seg) - lag):
                v += seg[i] * seg[i + lag]
            if v > best_v:
                best_v, best_p = v, lag
        times.append(t)
        f0s.append(sr / best_p if best_p else None)
    return times, f0s


def _median(vals: list[float]) -> float:
    s = sorted(vals)
    return s[len(s) // 2] if s else 0.0


def _pct70(vals: list[float]) -> float:
    # reference pitch = high baseline of the window (robust to the drop itself)
    s = sorted(vals)
    return s[min(len(s) - 1, int(len(s) * 0.7))] if s else 0.0


def detect_drops(times, f0s, drop_ratio: float = 0.62, min_run_frames: int = 6,
                 ref_window_s: float = 0.75) -> list[dict]:
    """Strong voiced runs far below the local median pitch (pathological drops,
    e.g. octave-like falls mid-word; ordinary phrase-final falls are shallower)."""
    hop = times[1] - times[0] if len(times) > 1 else 0.02
    win = max(3, int(ref_window_s / hop))
    smoothed: list[float | None] = []
    for i in range(len(f0s)):
        vals = [f for f in f0s[max(0, i - 2):i + 3] if f]
        smoothed.append(_median(vals) if vals else None)
    drops: list[dict] = []
    run: list[int] = []

    def flush(run_idx: list[int]):
        if len(run_idx) < min_run_frames:
            return
        vals = [smoothed[i] for i in run_idx if smoothed[i]]
        if not vals:
            return
        i0 = run_idx[0]
        lo = max(0, i0 - win // 2); hi = min(len(f0s), i0 + win // 2)
        ref_vals = [smoothed[j] for j in range(lo, hi) if smoothed[j]]
        ref = _pct70(ref_vals) if ref_vals else 0.0
        if not ref:
            return
        drops.append({
            "start": round(times[run_idx[0]], 2),
            "end": round(times[run_idx[-1]] + hop, 2),
            "f0_min": round(min(vals)),
            "f0_ref": round(ref),
            "ratio": round(min(vals) / ref, 2),
            "octave_like": 0.42 <= (min(vals) / ref) <= 0.58,
        })

    for i, f in enumerate(smoothed):
        is_drop = False
        if f:
            lo = max(0, i - win // 2); hi = min(len(f0s), i + win // 2)
            ref = _pct70([smoothed[j] for j in range(lo, hi) if smoothed[j]])
            is_drop = bool(ref and f < drop_ratio * ref)
        if is_drop:
            run.append(i)
        else:
            flush(run); run = []
    flush(run)
    return drops


def map_time_to_phrase(t: float, texts: list[str], t0: float, t1: float) -> str:
    """Proportional char mapping from voiced span [t0, t1] to concatenated text."""
    full = "".join(texts)
    if not full or t1 <= t0:
        return ""
    pos = int((t - t0) / (t1 - t0) * len(full))
    pos = max(0, min(len(full) - 1, pos))
    a = max(full.rfind("、", 0, pos), full.rfind("。", 0, pos))
    b1 = full.find("、", pos); b2 = full.find("。", pos)
    ends = [x for x in (b1, b2) if x >= 0]
    b = min(ends) if ends else len(full) - 1
    return full[a + 1:b + 1]


def check_voice(voice_wav: str, texts: list[str]) -> dict:
    times, f0s = f0_track(voice_wav)
    voiced = [t for t, f in zip(times, f0s) if f]
    if not voiced:
        return {"voice": voice_wav, "drops": []}
    t0, t1 = voiced[0], voiced[-1]
    drops = detect_drops(times, f0s)
    # sentence boundary times (proportional) to mark natural final falls
    flat = [s for t in texts for s in re.split(r"(?<=[。！？])", t) if s]
    total_chars = sum(len(s) for s in flat) or 1
    bounds, cum = [], 0
    for s in flat:
        cum += len(s)
        bounds.append(t0 + (t1 - t0) * cum / total_chars)
    for d in drops:
        d["phrase"] = map_time_to_phrase((d["start"] + d["end"]) / 2, texts, t0, t1)
        d["sentence_final"] = any(d["end"] >= b - 0.35 and d["start"] < b for b in bounds)
    return {"voice": str(voice_wav), "voiced_span": [round(t0, 2), round(t1, 2)], "drops": drops}


def apply_fixes(text: str, fixes: dict[str, str]) -> str:
    """Apply pronunciation overrides (surface -> spoken form) longest-first."""
    for surface in sorted(fixes, key=len, reverse=True):
        text = text.replace(surface, fixes[surface])
    return text
