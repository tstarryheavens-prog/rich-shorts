"""Caption timing: scene boundaries from voice silence or narration lengths."""
from __future__ import annotations

import bisect
import re
import subprocess
from dataclasses import dataclass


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


def silence_spans(wav: str, noise_db: float = -50.0, min_silence: float = 0.35) -> list[tuple[float, float]]:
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


def segment_times(scenes: list[dict], total: float, voice_wav: str | None = None,
                  expected_groups: int | None = None) -> list[tuple[float, float]]:
    """One (start, end) per scene. Voice silence segmentation preferred; fall back
    to narration-length-proportional splits of the full duration.
    expected_groups: total sentence count across scenes — spans are merged into
    exactly that many groups first (scene boundaries are then exact), which is
    robust when per-sentence synthesis gaps differ from intra-sentence pauses."""
    texts = [str(s.get("narration") or s.get("spoken_narration") or "") for s in scenes]
    if voice_wav:
        spans = silence_spans(voice_wav)
        target = expected_groups or len(scenes)
        if spans and len(spans) >= target:
            groups = [[a, b] for a, b in spans]
            while len(groups) > target:
                gaps = [groups[i + 1][0] - groups[i][1] for i in range(len(groups) - 1)]
                i = gaps.index(min(gaps))
                groups[i][1] = groups[i + 1][1]
                del groups[i + 1]
            starts = [g[0] for g in groups]
            out = []
            idx = 0
            for si, scene in enumerate(scenes):
                a = starts[idx] if idx < len(starts) else (out[-1][1] if out else 0.0)
                if si + 1 < len(scenes):
                    n_sent = max(1, len([s for s in re.split(r"(?<=[。！？])", texts[si]) if s]))
                    idx += n_sent
                    end = starts[idx] if idx < len(starts) else total
                else:
                    end = total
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


PARTICLES = ["から", "まで", "より", "だけ", "しか", "ほど", "では", "には", "へは", "とは",
             "ては", "では", "も", "は", "が", "を", "に", "へ", "と", "で", "の", "て"]
UNIT_SUFFIX = re.compile(r"\s?(トークン|kWh|GB|MB|秒|分|円|%|倍|位|人|件|万|千)")


def _w(s: str) -> float:
    return sum(1.0 if ord(c) > 255 else 0.58 for c in s)


def tokenize_units(text: str) -> list[str]:
    """Split into phrase units (bunsetsu-like): quoted spans and numeric+unit
    and ASCII words stay whole; Japanese runs break after particles/punctuation."""
    units: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in "「『":
            close = "」" if ch == "「" else "』"
            j = text.find(close, i)
            j = n - 1 if j < 0 else j
            units.append(text[i:j + 1]); i = j + 1; continue
        if ch.isascii() and ch.isalnum():
            # multi-token product names stay one unit: "Remo E2", "RTX 4070 Ti SUPER"
            j = i
            tokens = 0
            while tokens < 5:                                                              
                m = re.match(r"[A-Za-z][A-Za-z0-9._-]*|\d[\d,.]*", text[j:])                
                if not m:                                                                    
                    break                                                                    
                j += len(m.group(0))                                                       
                tokens += 1                                                                 
                m2 = re.match(r" +(?=[A-Za-z0-9])", text[j:])                               
                if not m2:                                                                  
                    break                                                                  
                j += len(m2.group(0))                                                       
            m = UNIT_SUFFIX.match(text[j:])
            if m:
                j += len(m.group(0))
            while j < n and text[j] in "、。！？":
                j += 1  # trailing punctuation stays with the product name
            m3 = re.match(r"[ァ-ヶー]+", text[j:])  # number+katakana word: 3ステップ is one unit
            if m3:
                j += len(m3.group(0))
                while j < n and text[j] in "、。！？":
                    j += 1
            # absorb a following particle so "AIが" / "Remo E2と" stay one unit
            for p in sorted(PARTICLES, key=len, reverse=True):
                if text.startswith(p, j):
                    j += len(p)
                    for p2 in ("が", "は", "も", "こそ", "だけ"):
                        if text.startswith(p2, j):
                            j += len(p2)
                            break
                    while j < n and text[j] in "、。！？":
                        j += 1
                    break
            units.append(text[i:j]); i = j; continue
        if ch.isdigit():
            j = i + 1
            while j < n and (text[j].isdigit() or text[j] in ",."):
                j += 1
            m = UNIT_SUFFIX.match(text[j:])
            if m:
                j += len(m.group(0))
            units.append(text[i:j]); i = j; continue
        j, found = i + 1, None
        while j < n:
            if text[j] in "、。！？":
                found = j + 1
                break
            if j - i >= 1:
                for p in PARTICLES:
                    if text.startswith(p, j) and (j + len(p)) - i >= 2:
                        found = j + len(p)
                        break
                if found:  # swallow a following secondary particle: のが/には/とは…
                    for p2 in ("が", "は", "も", "こそ", "だけ"):
                        if text.startswith(p2, found):
                            found += len(p2)
                            break
                    # swallow a following verb ending so 両立できます / 対応します
                    # / 逆転できる stay one unit instead of breaking at で・し
                    for ve in ("できます", "きません", "できる", "きます", "きる", "きた",
                               "くれます", "くれる", "くれた",
                               "します", "する", "した", "です", "ます", "だった",
                               "させます", "させる", "られる", "れる", "ない", "だ", "し"):
                        if text.startswith(ve, found):
                            found += len(ve)
                            break
                    for p2 in ("が", "は", "も", "こそ", "だけ"):
                        if text.startswith(p2, found):
                            found += len(p2)
                            break
                    while found < n and text[found] in "、。！？":
                        found += 1  # trailing punctuation stays with this unit
                    break
            j += 1
        if found is None:
            found = n
        units.append(text[i:found]); i = found
    return units


def wrap_units(units: list[str], max_w: float, scrap: bool = True) -> list[str]:
    """Greedy fill lines/chunks by display width without breaking units.
    Units up to 1.8x max_w (product names) go on their own line unsplit;
    longer units are hard-split with kinsoku adjustments. A trailing scrap
    of a few characters is pulled onto the previous line (slight overflow)
    instead of becoming an orphan line, and a line never starts with
    closing punctuation."""
    suffix_w = [0.0] * (len(units) + 1)
    for i in range(len(units) - 1, -1, -1):
        suffix_w[i] = suffix_w[i + 1] + _w(units[i])
    total_w = suffix_w[0]
    out: list[str] = []
    cur = ""
    for idx, u in enumerate(units):
        if scrap and cur and _w(cur) + _w(u) > max_w + 1.0 and suffix_w[idx] <= 4.5 \
                and _w(cur) + suffix_w[idx] <= max_w + 3.0:
            cur += "".join(units[idx:])  # 数文字残りなら前行に寄せる
            break
        if _w(u) > max_w and _w(u) <= max_w * 1.8:
            if cur and _w(cur) <= 4.5:
                cur += u  # 数文字の残りを商品名の行へ寄せる
                continue
            if cur:
                out.append(cur); cur = ""
            out.append(u)
            continue
        if _w(u) > max_w:  # hard-split long unit with kinsoku guards
            if cur:
                out.append(cur); cur = ""
            while _w(u) > max_w:
                k = 0; acc = 0.0
                while k < len(u) and acc + (1.0 if ord(u[k]) > 255 else 0.58) <= max_w:
                    acc += 1.0 if ord(u[k]) > 255 else 0.58; k += 1
                k = max(k, 1)
                # never end a line with an opening bracket; never start with closing punct
                if k > 1 and u[k - 1] in "「『（【":
                    k -= 1
                while k < len(u) and u[k] in "、。！？・ーっゃゅょゎ々）」』】":
                    k += 1
                out.append(u[:k]); u = u[k:]
            cur = u
            continue
        if cur and _w(cur) + _w(u) > max_w + 1.0:  # +1 char soft overflow packs bunsetsu better
            out.append(cur); cur = u
        else:
            cur += u
    if cur:
        out.append(cur)
    # 句読点・助詞で行頭に来る行は前行へ寄せる（禁則）
    merged: list[str] = []
    head_bad = "、。！？・ーっゃゅょゎ々）」』】.,"
    head_particles = ("は", "が", "を", "に", "へ", "と", "で", "の", "も", "から", "まで", "より", "だけ")
    for line in out:
        is_scrap_particle = len(line) <= 2 and line.startswith(head_particles)
        if merged and (line[:1] in head_bad or is_scrap_particle):
            merged[-1] += line
        else:
            merged.append(line)
    return merged


def style_chunk(lines: list[str], base_fs: int, emph_fs: int,
                cx: int, y_anchor: int, dy: int = 48) -> str:
    """ASS dialogue text from pre-wrapped lines: emphasis spans yellow+big,
    entrance slide-up/fade/pop via \\move \\fad and a \\t scale settle."""
    motion = (f"{{\\move({cx},{y_anchor + dy},{cx},{y_anchor})\\fad(90,110)"
              f"\\fscx115\\fscy115\\t(0,180,\\fscx100\\fscy100)\\fs{base_fs}}}")
    rendered: list[str] = []
    for line in lines:
        parts: list[str] = []
        pos = 0
        for m in EMPH_RE.finditer(line):
            if m.start() > pos:
                parts.append(line[pos:m.start()])
            parts.append(f"{{\\c&H0000FFFF&\\fs{emph_fs}&}}{m.group(0)}"
                         f"{{\\c&H00FFFFFF&\\fs{base_fs}&}}")
            pos = m.end()
        parts.append(line[pos:])
        rendered.append("".join(parts))
    return motion + "\\N".join(rendered)


# --- platform safe zones (V10) -------------------------------------------
# Fractions of frame width/height reserved for each platform's playback UI
# (top bar/tabs, bottom title+controls, right action rail). Presets are
# portrait-only: on landscape frames they are ignored (old layout kept).
@dataclass(frozen=True)
class SafeZone:
    """Reserved UI margins as fractions of width/height."""
    name: str
    top: float
    bottom: float
    left: float
    right: float

    def __post_init__(self):
        for k in ("top", "bottom", "left", "right"):
            v = float(getattr(self, k))
            if not 0.0 <= v < 0.5:
                raise ValueError(f"safe zone {k} は [0, 0.5) の分数が必要です: {v}")
        if self.left + self.right >= 0.9 or self.top + self.bottom >= 0.9:
            raise ValueError("safe zone のマージン合計が大きすぎます")

    def margins(self, width: int, height: int) -> dict:
        """Pixel margins for a frame: left/right/top/bottom + safe area."""
        left = int(round(self.left * width)); right = int(round(self.right * width))
        top = int(round(self.top * height)); bottom = int(round(self.bottom * height))
        return {"name": self.name, "left": left, "right": right, "top": top,
                "bottom": bottom, "safe_width": width - left - right,
                "safe_height": height - top - bottom,
                "cx": (left + (width - right)) // 2}


SAFE_ZONES: dict[str, SafeZone] = {
    # YouTube Shorts: slim top bar, tall bottom info panel, right rail.
    "shorts": SafeZone("shorts", top=0.10, bottom=0.28, left=0.045, right=0.15),
    # TikTok: top tabs, deepest bottom block (description/music), widest rail.
    "tiktok": SafeZone("tiktok", top=0.15, bottom=0.32, left=0.045, right=0.18),
    # Instagram Reels: tallest top header, bottom caption/audio block.
    "reels": SafeZone("reels", top=0.17, bottom=0.27, left=0.045, right=0.14),
}

_SAFE_ZONE_ALIASES = {
    "shorts": "shorts", "youtube-shorts": "shorts", "youtube_shorts": "shorts",
    "yt-shorts": "shorts", "youtube": "shorts",
    "tiktok": "tiktok", "tt": "tiktok",
    "reels": "reels", "ig-reels": "reels", "instagram": "reels", "ig": "reels",
}


def resolve_safe_zone(value) -> SafeZone | None:
    """Normalize a preset name / SafeZone / margins-dict to a SafeZone.

    ``None`` / ``""`` / ``"none"`` / ``"off"`` -> None (no safe zone, the
    pre-V10 layout). Unknown names raise ValueError listing valid presets.
    A dict with top/bottom/left/right fractions builds a custom zone.
    """
    if value is None:
        return None
    if isinstance(value, SafeZone):
        return value
    if isinstance(value, dict):
        return SafeZone(str(value.get("name") or "custom"),
                        top=float(value.get("top", 0.0)), bottom=float(value.get("bottom", 0.0)),
                        left=float(value.get("left", 0.0)), right=float(value.get("right", 0.0)))
    key = str(value).strip().lower()
    if key in ("", "none", "off", "no", "false"):
        return None
    canon = _SAFE_ZONE_ALIASES.get(key)
    if canon is None:
        raise ValueError(f"未知のセーフゾーン {value!r}（有効: none / shorts / tiktok / reels）")
    return SAFE_ZONES[canon]


def effective_safe_zone(value, width: int, height: int) -> SafeZone | None:
    """Safe zone applicable to this frame; presets are portrait-only, so
    landscape frames (height < width) keep the pre-V10 layout (None)."""
    zone = resolve_safe_zone(value)
    if zone is None or height < width:
        return None
    return zone


def list_safe_zones() -> list[str]:
    return sorted(SAFE_ZONES)


@dataclass(frozen=True)
class WordTiming:
    """One timed word/token span (seconds) from a TTS provider."""
    text: str
    start: float
    end: float


def _timing_from_item(item) -> WordTiming | None:
    if isinstance(item, WordTiming):
        t = item
    elif isinstance(item, (list, tuple)):
        if len(item) < 3:
            return None
        a, b, c = item[0], item[1], item[2]
        if isinstance(a, str):
            text, start, end = a, b, c
        elif isinstance(c, str):
            start, end, text = a, b, c
        else:
            return None
        try:
            t = WordTiming(str(text).strip(), float(start), float(end))
        except (TypeError, ValueError):
            return None
    elif isinstance(item, dict):
        text = item.get("word") or item.get("text") or item.get("token") or ""
        start = next((item[k] for k in ("start", "start_time", "startTime", "begin", "offset", "from")
                      if k in item), None)
        end = next((item[k] for k in ("end", "end_time", "endTime", "finish", "to")
                    if k in item), None)
        if end is None and start is not None and "duration" in item:
            try:
                end = float(start) + float(item["duration"])
            except (TypeError, ValueError):
                return None
        try:
            t = WordTiming(str(text).strip(), float(start), float(end))
        except (TypeError, ValueError):
            return None
    else:
        return None
    if not t.text:
        return None
    start = max(0.0, t.start)
    end = max(start + 0.01, t.end)  # clamp zero-length spans from rounded timestamps
    return WordTiming(t.text, start, end)


def normalize_word_timings(data) -> list[WordTiming]:
    """Normalize TTS word-timestamp JSON of many shapes to sorted WordTimings.

    Accepted: a flat list of {word|text, start|start_time|offset,
    end|end_time|duration} dicts (also [text, start, end] triples), or a
    dict/list nesting them under words/segments/utterances (e.g. the
    {segments: [{words: [...]}]} shape of faster-whisper / Irodori-style
    segment responses). Invalid items are dropped; result is time-sorted.
    """
    out: list[WordTiming] = []

    def add(item) -> None:
        t = _timing_from_item(item)
        if t is not None:
            out.append(t)

    def walk(d) -> None:
        if d is None:
            return
        if isinstance(d, WordTiming):
            add(d); return
        if isinstance(d, dict):
            for key in ("words", "word_timings", "wordTimestamps", "timestamps", "tokens"):
                if isinstance(d.get(key), list):
                    for it in d[key]:
                        walk(it)
                    return
            for key in ("segments", "utterances", "sentences", "chunks"):
                if isinstance(d.get(key), list):
                    for seg in d[key]:
                        walk(seg)
                    return
            add(d); return
        if isinstance(d, (list, tuple)):
            # a single [text, start, end] triple passed as the whole input
            if len(d) == 3 and isinstance(d[0], str):
                try:
                    float(d[1]); float(d[2])
                except (TypeError, ValueError):
                    pass
                else:
                    add(d); return
            for it in d:
                walk(it)

    walk(data)
    out.sort(key=lambda t: (t.start, t.end))
    return out


def load_word_timings(path: str) -> list[WordTiming]:
    """Load and normalize a word-timestamp JSON file (see normalize_word_timings)."""
    import json
    from pathlib import Path as _P
    return normalize_word_timings(json.loads(_P(path).read_text(encoding="utf-8")))


def estimate_word_spans(text: str, start: float, end: float) -> list[WordTiming]:
    """Fallback word spans: tokenize_units() phrases split proportionally to
    display width over [start, end] (the existing char-proportion fallback,
    refined to phrase units). First span starts exactly at `start`, last
    ends exactly at `end`."""
    clean = re.sub(r"\s+", " ", text).strip()
    units = tokenize_units(clean)
    if not units:
        return []
    weights = [max(0.01, _w(u)) for u in units]
    total_w = sum(weights)
    dur = max(0.0, end - start)
    out: list[WordTiming] = []
    acc = 0.0
    for u, w in zip(units, weights):
        a = start + dur * acc / total_w
        acc += w
        b = start + dur * acc / total_w
        out.append(WordTiming(u, a, b))
    out[-1] = WordTiming(out[-1].text, out[-1].start, start + dur)
    return out


def word_spans_for_text(text: str, start: float, end: float,
                        word_timings: list[WordTiming] | None = None) -> list[WordTiming]:
    """Word spans for one sentence within [start, end].

    With TTS timings overlapping the interval: if their concatenated text
    matches the sentence (ignoring whitespace), every phrase unit borrows
    its times by character-offset interpolation inside the timing that
    covers it -- so TTS word tokenization may differ from tokenize_units().
    Otherwise (e.g. kana readings vs kanji script) fall back to width-
    proportional estimates clamped to the overlapping timings' bounds.
    Without usable timings: estimate_word_spans() over [start, end].
    Spans are monotonic, clipped to [start, end] widened only by the
    timings' own bounds in the mismatch branch (caller clamps to scene)."""
    clean = re.sub(r"\s+", " ", text).strip()
    units = tokenize_units(clean)
    if not units:
        return []
    if not word_timings:
        return estimate_word_spans(clean, start, end)
    cand = [t for t in word_timings if t.end > start and t.start < end]
    if not cand:
        return estimate_word_spans(clean, start, end)
    norm = lambda s: re.sub(r"\s+", "", s)
    concat_norm = norm("".join(t.text for t in cand))
    if concat_norm and concat_norm == norm(clean):
        cum: list[int] = []
        acc = 0
        for t in cand:
            acc += len(norm(t.text))
            cum.append(acc)

        def time_at(npos: float) -> float:
            if npos <= 0:
                return cand[0].start
            if npos >= cum[-1]:
                return cand[-1].end
            i = bisect.bisect_right(cum, npos)
            seg_start_n = cum[i - 1] if i else 0
            seg_len = cum[i] - seg_start_n
            frac = (npos - seg_start_n) / seg_len if seg_len else 0.0
            t = cand[i]
            return t.start + frac * (t.end - t.start)

        spans: list[WordTiming] = []
        pos = 0  # char offset in clean
        npos = 0  # non-whitespace offset in clean
        for u in units:
            u_n0 = npos
            npos += len(norm(u))
            pos += len(u)
            spans.append(WordTiming(u, time_at(u_n0), time_at(npos)))
        # enforce monotonic non-decreasing starts/ends
        fixed: list[WordTiming] = []
        prev_end = spans[0].start
        for sp in spans:
            a = max(sp.start, prev_end)
            b = max(sp.end, a + 0.01)
            fixed.append(WordTiming(sp.text, a, b))
            prev_end = b
        return fixed
    s2, e2 = max(start, cand[0].start), min(end, cand[-1].end)
    if e2 <= s2:
        return estimate_word_spans(clean, start, end)
    return estimate_word_spans(clean, s2, e2)


def _karaoke_text(clines: list[str], spans: list[WordTiming], sentence: str,
                  ev_start: float, base_fs: int, emph_fs: int,
                  cx: int, y_anchor: int, dy: int = 48) -> str | None:
    """ASS dialogue text with \\kf karaoke sweeps: each phrase piece gets
    {\\kf<centiseconds>} for its speech duration relative to ev_start, so
    libass fills it from SecondaryColour (highlight) to PrimaryColour.
    Pieces are the unit/line fragments of the wrapped lines (hard-split
    units share their duration width-proportionally). Returns None when
    lines/units do not exactly partition the sentence (caller falls back
    to style_chunk)."""
    if "".join(clines) != sentence or "".join(s.text for s in spans) != sentence:
        return None
    motion = (f"{{\\move({cx},{y_anchor + dy},{cx},{y_anchor})\\fad(90,110)"
              f"\\fscx115\\fscy115\\t(0,180,\\fscx100\\fscy100)\\fs{base_fs}}}")
    emph = [m.span() for m in EMPH_RE.finditer(sentence)]
    # unit char ranges
    unit_ranges: list[tuple[int, int, WordTiming]] = []
    off = 0
    for sp in spans:
        unit_ranges.append((off, off + len(sp.text), sp))
        off += len(sp.text)

    def char_time(sp: WordTiming, ua: int, pos: int) -> float:
        # width-weighted position of sentence char `pos` inside its unit
        seg = sp.text
        k = pos - ua
        tot = _w(seg) or 1.0
        return sp.start + (_w(seg[:k]) / tot) * (sp.end - sp.start)

    pieces: list[tuple[int, str, float, float, bool]] = []  # line_idx, text, t0, t1, emph
    line_off = 0
    for li, line in enumerate(clines):
        le = line_off + len(line)
        for ua, ub, sp in unit_ranges:
            a, b = max(ua, line_off), min(ub, le)
            if a >= b:
                continue
            is_emph = any(a < eb and b > ea for ea, eb in emph)
            pieces.append((li, sentence[a:b], char_time(sp, ua, a), char_time(sp, ua, b), is_emph))
        line_off = le
    rendered: list[str] = []
    cur_line = -1
    parts: list[str] = []
    # cumulative centisecond rounding so piece durations sum to the span
    prev_cs = int(round((pieces[0][2] - ev_start) * 100)) if pieces else 0
    prev_cs = max(0, prev_cs)
    for li, txt, t0, t1, is_emph in pieces:
        if li != cur_line:
            if parts:
                rendered.append("".join(parts))
            parts = []
            cur_line = li
        end_cs = max(prev_cs, int(round((t1 - ev_start) * 100)))
        cs = end_cs - prev_cs
        prev_cs = end_cs
        esc = txt.replace("{", "\\{").replace("}", "\\}")
        if is_emph:
            parts.append(f"{{\\kf{cs}\\fs{emph_fs}}}{esc}{{\\fs{base_fs}}}")
        else:
            parts.append(f"{{\\kf{cs}}}{esc}")
    if parts:
        rendered.append("".join(parts))
    return motion + "\\N".join(rendered)


def _srt_ts(sec: float) -> str:
    sec = max(0.0, sec)
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def srt_text(scenes: list[dict], spans: list[tuple[float, float]]) -> str:
    """Sidecar SRT text: one cue per sentence, times split within each
    scene span by display width (same proportional fallback as ASS when no
    real speech segmentation was available). Cue text is plain narration
    (no ASS tags / line wrapping), so players and YouTube can re-wrap it."""
    cues: list[str] = []
    n = 0
    for scene, (a, b) in zip(scenes, spans):
        text = re.sub(r"\s+", " ", str(
            scene.get("narration") or scene.get("spoken_narration") or "")).strip()
        if not text:
            continue
        sentences = [s.strip() for s in re.split(r"(?<=[。！？])", text) if s.strip()]
        if not sentences:
            sentences = [text]
        weights = [max(1.0, _w(s)) for s in sentences]
        total_w = sum(weights)
        cur = max(0.0, a)
        for i, sent in enumerate(sentences):
            # cumulative from scene start (cur tracks sentence start)
            nxt = b if i == len(sentences) - 1 else a + (b - a) * sum(weights[:i + 1]) / total_w
            n += 1
            cues.append(f"{n}\n{_srt_ts(cur)} --> {_srt_ts(max(nxt, cur + 0.1))}\n{sent}\n")
            cur = nxt
    return "\n".join(cues) + ("\n" if cues else "")


def make_srt(path: str, scenes: list[dict], spans: list[tuple[float, float]]) -> str:
    """Write srt_text() to `path` (UTF-8). Returns path."""
    from pathlib import Path as _P
    _P(path).write_text(srt_text(scenes, spans), encoding="utf-8")
    return path


def make_ass(path: str, scenes: list[dict], spans: list[tuple[float, float]],
             width: int = 1080, height: int = 1920, font_name: str = "Zen Maru Gothic",
             karaoke: bool = False, word_timings=None, safe_zone=None) -> str:
    # karaoke=True (or word_timings given): per-phrase \kf highlight sweeps.
    # word_timings accepts raw TTS JSON shapes, a list[WordTiming], or a
    # JSON file path; None means estimate spans by width proportion.
    timings: list[WordTiming] | None = None
    if word_timings is not None:
        if isinstance(word_timings, str):
            timings = load_word_timings(word_timings)
        else:
            timings = normalize_word_timings(word_timings)
        karaoke = True
    if timings is not None and not timings:
        timings = None
    # fontsize: big like portrait, but capped by height so landscape lines
    # stay wide (1920x1080 -> 120px, per_line ~14) instead of 240px/7chars
    fontsize = max(34, min(width // 8, height // 9))
    emph_fs = int(fontsize * 1.25)
    # V10 safe zone: None (default) keeps the pre-V10 layout exactly --
    # side margins width//24, bottom anchor height//5, full-frame centre.
    # A preset reserves the platform UI margins: style MarginL/R become the
    # side reservations, the caption anchor rises above the bottom UI block
    # (max of the old height//5 and the preset bottom), the \\move centre
    # shifts to the safe-area centre, and wrapping/fitting uses the safe
    # width instead of 98% of the frame.
    zone = effective_safe_zone(safe_zone, width, height)
    zm = zone.margins(width, height) if zone is not None else None
    if zm is not None:
        margin_l, margin_r = zm["left"], zm["right"]
        margin_v = max(height // 5, zm["bottom"])
        cx_anchor = zm["cx"]
        usable_w = float(zm["safe_width"])
    else:
        margin_l = margin_r = width // 24                   # minimal side margins: use the width
        margin_v = height // 5
        cx_anchor = width // 2
        usable_w = width * 0.98
    per_line = max(5, int((width - margin_l - margin_r) / fontsize))
    chunk_max = per_line * 2                  # 2 lines max per caption event
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{font_name},{fontsize},&H00FFFFFF,&H0000FFFF,&H96000000,&H64000000,-1,0,0,0,100,100,1,0,1,3,1,2,{margin_l},{margin_r},{margin_v},1
Style: CaptionHL,{font_name},{emph_fs},&H0000FFFF,&H0000FFFF,&H96000000,&H64000000,-1,0,0,0,100,100,1,0,1,3,1,2,{margin_l},{margin_r},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [head]
    for scene, (a, b) in zip(scenes, spans):
        text = str(scene.get("narration") or scene.get("spoken_narration") or "")
        if not text:
            continue
        # 一文 = 1 event block (never split a sentence across caption events).
        # Long sentences use more lines (up to 5) and the vertical space
        # instead of shrinking to <=3 lines; size only drops when the
        # block would exceed max lines / max block height.
        clean = re.sub(r"\s+", " ", text).strip()
        sentences = [s for s in re.split(r"(?<=[。！？])", clean) if s]
        weights = [max(1.0, _w(s)) for s in sentences]
        total_w = sum(weights)
        eff_a = max(0.0, a - 0.15)  # lead-in: appear with speech onset
        cur_t = eff_a
        max_block_h = height * 0.68
        for i, sent in enumerate(sentences):
            sent_w = weights[i]
            sent_units = tokenize_units(sent)
            # largest font that fits: <=5 lines, block height <=58% of frame,
            # widest rendered line (emphasis counts 1.25x) within usable width;
            # scrap pull-up is disabled during the search (it would create
            # over-wide merged lines) and applied afterwards only if it fits.
            fs_ev = fontsize
            clines = wrap_units(sent_units, max(4, int(usable_w // fs_ev)), scrap=False)
            while fs_ev > width // 20:
                per_try = max(4, int(usable_w // fs_ev))
                clines_try = wrap_units(sent_units, per_try, scrap=False)
                def _eff_w_try(line: str) -> float:
                    w = _w(line)
                    for m in EMPH_RE.finditer(line):
                        w += 0.25 * _w(m.group(0))
                    return w
                eff_max = max((_eff_w_try(l) for l in clines_try), default=1.0)
                if len(clines_try) <= 6 and len(clines_try) * fs_ev * 1.3 <= max_block_h \
                        and eff_max * fs_ev <= usable_w:
                    clines = clines_try
                    break
                clines = clines_try
                fs_ev -= 3
            emph_ev = int(fs_ev * 1.25)
            # pull a few-char scrap line up only when the merged line still fits
            if len(clines) >= 2 and _w(clines[-1]) <= 4.5:
                merged = clines[-2] + clines[-1]
                if _eff_w_try(merged) * fs_ev <= usable_w:
                    clines = clines[:-2] + [merged]
            # final fit clamp: measure the widest rendered line (emphasis spans
            # render 1.25x wider) and shrink the event size to fit the frame
            def _eff_w(line: str) -> float:
                w = _w(line)
                for m in EMPH_RE.finditer(line):
                    w += 0.25 * _w(m.group(0))
                return w
            max_line_em = max((_eff_w(l) for l in clines), default=1.0)
            if max_line_em * fs_ev > usable_w:
                fs_ev = max(width // 20, int(usable_w / max_line_em))
                emph_ev = int(fs_ev * 1.25)
            nxt = b if i == len(sentences) - 1 else cur_t + (b - eff_a) * sent_w / total_w
            rendered: str | None = None
            ev_a, ev_b = cur_t, nxt
            if karaoke:
                wspans = word_spans_for_text(sent, cur_t, nxt, timings)
                if wspans:
                    if timings:
                        # true TTS times win: event spans the spoken words,
                        # clamped to the scene span so events never overlap
                        # the neighbouring scene's block
                        ev_a = max(0.0, wspans[0].start)
                        ev_b = max(ev_a + 0.1, min(wspans[-1].end, b)) if b > ev_a else nxt
                    rendered = _karaoke_text(clines, wspans, sent, ev_a,
                                             fs_ev, emph_ev, cx_anchor, height - margin_v)
            if rendered is None:
                rendered = style_chunk(clines, fs_ev, emph_ev, cx_anchor, height - margin_v)
            lines.append(
                f"Dialogue: 0,{_ts(ev_a)},{_ts(ev_b)},Caption,,0,0,0,,"
                f"{rendered}\n"
            )
            cur_t = nxt
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(lines))
    return path
