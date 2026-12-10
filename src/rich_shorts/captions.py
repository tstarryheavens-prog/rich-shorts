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
            # merge adjacent spans with the smallest gaps first until exactly
            # len(scenes) groups remain: scene gaps are the largest silences,
            # intra-scene TTS pauses get merged away.
            groups = [[a, b] for a, b in spans]
            while len(groups) > len(scenes):
                gaps = [groups[i + 1][0] - groups[i][1] for i in range(len(groups) - 1)]
                i = gaps.index(min(gaps))
                groups[i][1] = groups[i + 1][1]
                del groups[i + 1]
            out = []
            for i, (a, _b) in enumerate(groups):
                end = groups[i + 1][0] if i + 1 < len(groups) else total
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


EMPH_RE = re.compile(r"(「[^」]{1,20}」|『[^』]{1,20}』|\d[\d,]*\s?(?:%|円|GB|MB|秒|分|倍|位|人|件|kWh|トークン|万|千))")


def style_chunk(text: str, per_line: int, base_fs: int, emph_fs: int,
                cx: int, y_anchor: int, dy: int = 48) -> str:
    """ASS dialogue text: phrase refills with \\N, emphasis spans in yellow+big,
    entrance slide-up/fade/pop via \\move \\fad and a \\t scale settle."""
    motion = (f"{{\\move({cx},{y_anchor + dy},{cx},{y_anchor})\\fad(160,120)"
              f"\\fscx125\\fscy125\\t(0,200,\\fscx100\\fscy100)}}")
    out: list[str] = [motion]
    visible = 0

    def emit(seg: str) -> None:
        nonlocal visible
        for ch in seg:
            if visible >= per_line:
                out.append("\\N")
                visible = 0
            out.append(ch)
            visible += 1

    pos = 0
    for m in EMPH_RE.finditer(text):
        if m.start() > pos:
            emit(text[pos:m.start()])
        out.append(f"{{\\c&H0000FFFF&\\fs{emph_fs}&}}")
        emit(m.group(0))
        out.append(f"{{\\c&H00FFFFFF&\\fs{base_fs}&}}")
        pos = m.end()
    emit(text[pos:])
    return "".join(out)


def make_ass(path: str, scenes: list[dict], spans: list[tuple[float, float]],
             width: int = 1080, height: int = 1920, font_name: str = "Noto Sans CJK JP") -> str:
    fontsize = max(32, width // 10)           # ~10% of width: big phone-readable captions
    emph_fs = int(fontsize * 1.3)
    margin_lr = width // 16                   # Shorts right-rail avoidance
    margin_v = height // 5
    per_line = max(5, int((width - 2 * margin_lr) / fontsize))
    chunk_max = per_line * 2                  # 2 lines max per caption event
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{font_name},{fontsize},&H00FFFFFF,&H0000FFFF,&H96000000,&H64000000,-1,0,0,0,100,100,1,0,1,3,1,2,{margin_lr},{margin_lr},{margin_v},1
Style: CaptionHL,{font_name},{emph_fs},&H0000FFFF,&H0000FFFF,&H96000000,&H64000000,-1,0,0,0,100,100,1,0,1,3,1,2,{margin_lr},{margin_lr},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [head]
    for scene, (a, b) in zip(scenes, spans):
        text = str(scene.get("narration") or scene.get("spoken_narration") or "")
        if not text:
            continue
        # split long narration into <=chunk_max-char chunks at phrase boundaries
        clean = re.sub(r"\s+", " ", text).strip()
        chunks: list[str] = []
        cur = ""
        for part in re.split(r"(?<=[、。！？])", clean):
            if cur and len(cur) + len(part) > chunk_max:
                chunks.append(cur)
                cur = part
            else:
                cur += part
            while len(cur) > chunk_max:  # single long phrase: hard-split
                chunks.append(cur[:chunk_max])
                cur = cur[chunk_max:]
        if cur:
            chunks.append(cur)
        chunks = chunks or [clean]
        step = (b - a) / len(chunks)
        for i, chunk in enumerate(chunks):
            lines.append(
                f"Dialogue: 0,{_ts(a + i * step)},{_ts(a + (i + 1) * step)},Caption,,0,0,0,,"
                f"{style_chunk(chunk, per_line, fontsize, emph_fs, width // 2, height - margin_v)}\n"
            )
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(lines))
    return path
