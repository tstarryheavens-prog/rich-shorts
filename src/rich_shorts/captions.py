"""Caption timing: scene boundaries from voice silence or narration lengths."""
from __future__ import annotations

import re
import subprocess


def probe_duration(path: str) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        capture_output=True, text=True, check=True).stdout
    return float(out.strip())


def probe_size(path: str) -> tuple[int, int]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0", path],
        capture_output=True, text=True, check=True).stdout.strip()
    w, h = out.split(",")
    return int(w), int(h)


def silence_spans(wav: str, noise_db: float = -45.0, min_silence: float = 0.35) -> list[tuple[float, float]]:
    """Speech spans (start, end) between silences via silencedetect (stderr parse)."""
    dur = probe_duration(wav)
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", wav,
         "-af", f"silencedetect=noise={noise_db}dB:d={min_silence}", "-f", "null", "-"],
        capture_output=True, text=True)
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    spans, cur = [], 0.0
    # pair starts/ends in order
    events = sorted([(t, "s") for t in starts] + [(t, "e") for t in ends])
    for t, kind in events:
        if kind == "s":
            if cur < t:
                spans.append((cur, t))
        else:
            cur = t
    if cur < dur:
        spans.append((cur, dur))
    return [(a, b) for a, b in spans if b - a > 0.15]


def segment_times(scenes: list[dict], total: float, voice_wav: str | None = None) -> list[tuple[float, float]]:
    """One (start, end) per scene. Voice silence segmentation preferred; fall back
    to narration-length-proportional splits of the full duration."""
    texts = [str(s.get("narration") or s.get("spoken_narration") or "") for s in scenes]
    if voice_wav:
        spans = silence_spans(voice_wav)
        if spans and len(spans) >= len(scenes):
            # merge overflow spans into the nearest scene by proportional index
            picked = [spans[round(i * (len(spans) - 1) / max(1, len(scenes) - 1))] if len(scenes) > 1 else spans[0]
                      for i in range(len(scenes))]
            out = []
            for i, (a, _b) in enumerate(picked):
                end = picked[i + 1][0] if i + 1 < len(picked) else total
                out.append((a, max(end, a + 0.1)))
            return out
    weights = [max(1, len(t)) for t in texts] or [1] * len(scenes)
    tot = sum(weights)
    out, cur = [], 0.0
    for w in weights:
        nxt = cur + total * w / tot
        out.append((cur, nxt))
        cur = nxt
    if out:
        out[-1] = (out[-1][0], total)
    return out


def _ts(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600); m = int(sec % 3600 // 60); s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def wrap_ja(text: str, per_line: int = 14, max_lines: int = 3) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    lines = [text[i:i + per_line] for i in range(0, len(text), per_line)][:max_lines]
    return "\\N".join(lines)


def make_ass(path: str, scenes: list[dict], spans: list[tuple[float, float]],
             width: int = 1080, height: int = 1920, font_name: str = "Noto Sans CJK JP") -> str:
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{font_name},{max(34, width // 20)},&H00FFFFFF,&H0000FFFF,&H96000000,&H64000000,-1,0,0,0,100,100,1,0,1,3,1,2,{width // 12},{width // 12 + width // 9},{height // 5},1
Style: CaptionHL,{font_name},{max(34, width // 20)},&H0000D8FF,&H0000FFFF,&H96000000,&H64000000,-1,0,0,0,100,100,1,0,1,3,1,2,{width // 12},{width // 12 + width // 9},{height // 5},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [head]
    for scene, (a, b) in zip(scenes, spans):
        text = str(scene.get("narration") or scene.get("spoken_narration") or "")
        if not text:
            continue
        # split long narration into <=42-char chunks shown sequentially over the span
        clean = re.sub(r"\s+", " ", text).strip()
        chunks = [clean[i:i + 42] for i in range(0, len(clean), 42)] or [clean]
        step = (b - a) / len(chunks)
        for i, chunk in enumerate(chunks):
            lines.append(
                f"Dialogue: 0,{_ts(a + i * step)},{_ts(a + (i + 1) * step)},Caption,,0,0,0,,{wrap_ja(chunk)}\n"
            )
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(lines))
    return path
