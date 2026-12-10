"""Publish artifacts: best-frame thumbnail (title burned in), SRT sidecar
and a YouTube description template with UTM-tagged URLs and hashtags.

Stdlib + ffmpeg only. All functions are usable stand-alone on any finished
mp4; enrich.enhance/compose can also emit them next to the rendered video.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import captions as cap

# --------------------------------------------------------------------------
# Best-frame selection
# --------------------------------------------------------------------------

SCORE_W = 160  # proxy frames are scored at 160x160 grayscale


def _frame_sharpness(video: str, t: float) -> float | None:
    """Sharpness score for the frame at `t`: mean neighbouring-pixel
    difference of a small grayscale proxy, penalised toward 0 for
    near-black / near-white frames (fades, CTA dim panels, blanks)."""
    try:
        r = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", video,
             "-frames:v", "1", "-vf", f"scale={SCORE_W}:{SCORE_W},format=gray",
             "-f", "rawvideo", "-"],
            capture_output=True, check=True, timeout=60)
    except Exception:
        return None
    data = r.stdout
    if len(data) < SCORE_W * SCORE_W:
        return None
    n = SCORE_W * SCORE_W
    mean = sum(data) / n
    if mean < 12 or mean > 243:
        penalty = 0.05
    elif mean < 30 or mean > 225:
        penalty = 0.4
    else:
        penalty = 1.0
    diff = 0.0
    cnt = 0
    prev = data[0]
    for i in range(1, n):
        if i % SCORE_W:  # skip row wrap for the horizontal term
            diff += abs(data[i] - prev)
            cnt += 1
        prev = data[i]
    for i in range(SCORE_W, n):
        diff += abs(data[i] - data[i - SCORE_W])
        cnt += 1
    edge = diff / cnt if cnt else 0.0
    # variance term keeps flat-but-bright cards (low edge) below real scenes
    var = sum((b - mean) ** 2 for b in data[::7]) / len(data[::7])
    return penalty * (edge + 0.02 * (var ** 0.5))


def candidate_times(dur: float, spans: list[tuple[float, float]] | None = None,
                    avoid_tail_sec: float = 0.0, max_candidates: int = 9) -> list[float]:
    """Candidate thumbnail times: scene midpoints (preferred), else an even
    spread. Times are kept inside the video and out of the final
    `avoid_tail_sec` (e.g. the CTA end card); the opening 0.4s is avoided
    unless the video is very short."""
    hi = dur - avoid_tail_sec
    if hi < 0.6:  # too short / tail covers everything: use the whole video
        hi = dur
    lo = 0.4 if dur >= 2.0 else 0.05
    cand: list[float] = []
    if spans:
        cand = [(a + b) / 2.0 for a, b in spans]
    if not cand:
        n = min(max_candidates, 5)
        cand = [lo + (hi - lo) * (i + 0.5) / n for i in range(n)]
    out: list[float] = []
    for t in cand:
        if t < lo or t > hi - 0.05:
            continue  # outside the usable window (e.g. a midpoint in the CTA tail)
        if all(abs(t - x) > 0.25 for x in out):
            out.append(round(t, 3))
    if not out:  # every candidate fell in a dead zone: even spread over the window
        n = 3
        out = [round(lo + (hi - lo) * (i + 0.5) / n, 3) for i in range(n)]
    return out[:max_candidates]


def pick_best_frame(video: str, spans: list[tuple[float, float]] | None = None,
                    avoid_tail_sec: float = 0.0, at: float | None = None,
                    dur: float | None = None) -> dict:
    """Score candidate frames of `video` and return the sharpest usable one.

    Returns {"time", "score", "candidates": [{"time", "score"}, ...]}.
    `at` pins a single time (scoring still runs for the report)."""
    if dur is None:
        dur = cap.probe_duration(video)
    times = [round(float(at), 3)] if at is not None else \
        candidate_times(dur, spans, avoid_tail_sec)
    scored = []
    for t in times:
        s = _frame_sharpness(video, t)
        scored.append({"time": t, "score": round(s, 4) if s is not None else None})
    usable = [c for c in scored if c["score"] is not None]
    if not usable:
        raise RuntimeError(f"no decodable frame found in {video}")
    best = max(usable, key=lambda c: c["score"])
    return {"time": best["time"], "score": best["score"], "candidates": scored,
            "duration": round(dur, 3)}


# --------------------------------------------------------------------------
# Thumbnail export (best frame + title burned in)
# --------------------------------------------------------------------------

def _title_lines(title: str, width: int, fontsize: int) -> list[str]:
    clean = re.sub(r"\s+", " ", title or "").strip()
    if not clean:
        return []
    max_units = max(4, int(width * 0.9 / fontsize))
    lines = cap.wrap_units(cap.tokenize_units(clean), max_units, scrap=True)
    return lines[:3]


def _fit_fontsize(width: int, lines: list[str], base: int) -> int:
    fs = base
    while fs > 16 and lines:
        widest = max((sum(1.0 if ord(c) > 255 else 0.58 for c in l) for l in lines), default=1.0)
        if widest * fs <= width * 0.9:
            break
        fs -= 4
    return fs


def make_thumbnail(video: str, out_path: str, title: str = "",
                   font: str | None = None, at: float | None = None,
                   spans: list[tuple[float, float]] | None = None,
                   avoid_tail_sec: float = 0.0, width: int | None = None,
                   height: int | None = None) -> dict:
    """Export the best frame of `video` as a still image (format from the
    output suffix, e.g. .jpg/.png) with `title` burned in when given:
    white bold text with a black outline on a translucent band near the
    top, auto-shrunk / wrapped to fit the frame width.

    Returns {"path", "time", "score", "candidates", "width", "height",
    "title_lines", "title"}."""
    from .enrich import find_font, _esc_filter_path
    font = find_font(font)
    dur = cap.probe_duration(video)
    vw, vh = cap.probe_size(video)
    pick = pick_best_frame(video, spans=spans, avoid_tail_sec=avoid_tail_sec,
                           at=at, dur=dur)
    t = pick["time"]
    ow, oh = (width or vw), (height or vh)
    # scale only when a resize was asked for, or to an even size for yuv420p jpg
    filters: list[str] = []
    if (ow, oh) != (vw, vh):
        filters.append(f"scale={ow}:{oh}:flags=lanczos")
    lines = _title_lines(title, ow, max(34, ow // 9))
    fs = _fit_fontsize(ow, lines, max(34, ow // 9))
    with tempfile.TemporaryDirectory() as td:
        if lines:
            band_h = int(fs * 1.45 * len(lines)) + fs // 2
            # translucent band behind the title (readable on any frame)
            filters.append(
                f"drawbox=x=0:y=0:w=iw:h={band_h}:color=black@0.45:t=fill")
            for i, line in enumerate(lines):
                tf = Path(td, f"title{i}.txt")
                tf.write_text(line, encoding="utf-8")
                y = fs // 2 + i * int(fs * 1.45)
                filters.append(
                    f"drawtext=fontfile={_esc_filter_path(font)}:textfile=title{i}.txt"
                    f":fontsize={fs}:fontcolor=white:borderw=3:bordercolor=black@0.8"
                    f":x=(w-text_w)/2:y={y}:box=0")
        vf = ",".join(filters) if filters else "null"
        graph = f"[0:v]{vf}[vout]"
        Path(td, "graph.txt").write_text(graph, encoding="utf-8")
        out_abs = os.path.abspath(out_path)
        Path(out_abs).parent.mkdir(parents=True, exist_ok=True)
        cmd = ["ffmpeg", "-y", "-ss", f"{t:.3f}", "-i", os.path.abspath(video),
               "-filter_complex_script", "graph.txt", "-map", "[vout]",
               "-frames:v", "1", "-q:v", "2", out_abs]
        r = subprocess.run(cmd, cwd=td, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"ffmpeg failed:\n{' '.join(cmd)}\n{r.stderr[-3000:]}")
    return {"path": str(out_path), "time": t, "score": pick["score"],
            "candidates": pick["candidates"], "width": ow, "height": oh,
            "title": title or "", "title_lines": lines,
            "bytes": Path(out_abs).stat().st_size}


# --------------------------------------------------------------------------
# UTM URLs, hashtags, description template
# --------------------------------------------------------------------------

def add_utm(url: str, source: str = "youtube", medium: str = "shorts",
            campaign: str = "", content: str = "") -> str:
    """Return `url` with utm_source/medium/campaign/content set (existing
    values replaced, other query params and the fragment preserved).
    Empty campaign/content are omitted; an empty URL stays empty."""
    if not url or not str(url).strip():
        return ""
    parts = urlsplit(str(url).strip())
    params = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
              if not k.startswith("utm_")]
    for key, val in (("utm_source", source), ("utm_medium", medium),
                     ("utm_campaign", campaign), ("utm_content", content)):
        if val:
            params.append((key, str(val)))
    return urlunsplit((parts.scheme, parts.netloc, parts.path,
                       urlencode(params), parts.fragment))


def normalize_hashtags(tags) -> list[str]:
    """Normalize hashtag input (list, or a comma/space separated string)
    to a de-duplicated list of `#tag` strings: leading `#` stripped then
    re-added, internal whitespace removed, empties dropped."""
    if tags is None:
        return []
    if isinstance(tags, str):
        raw = re.split(r"[\s,、]+", tags)
    else:
        raw = []
        for t in tags:
            raw.extend(re.split(r"[\s,、]+", str(t)))
    out: list[str] = []
    seen: set[str] = set()
    for t in raw:
        tag = re.sub(r"\s+", "", t.strip().lstrip("#"))
        if not tag:
            continue
        key = tag.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(f"#{tag}")
    return out


def make_description(title: str = "", body: str = "", url: str = "",
                     source_label: str = "", hashtags=None,
                     utm_source: str = "youtube", utm_medium: str = "shorts",
                     utm_campaign: str = "", utm_content: str = "",
                     add_shorts_tag: bool = True) -> str:
    """Render the description template:

        <title>

        <body (scenes narration joined by caller/script)>

        出典: <UTM付きURL>            (only when url given; label optional)
        #tag1 #tag2 #Shorts
    """
    tags = normalize_hashtags(hashtags)
    if add_shorts_tag and "#shorts" not in {t.lower() for t in tags}:
        tags.append("#Shorts")
    utm_url = add_utm(url, utm_source, utm_medium, utm_campaign, utm_content)
    sections: list[str] = []
    if title and str(title).strip():
        sections.append(str(title).strip())
    if body and str(body).strip():
        sections.append(str(body).strip())
    if utm_url:
        label = str(source_label).strip()
        sections.append(f"{label}: {utm_url}" if label else f"出典: {utm_url}")
    if tags:
        sections.append(" ".join(tags))
    return "\n\n".join(sections) + "\n"


def description_from_script(script_json: str, *, title: str | None = None,
                            url: str = "", source_label: str = "",
                            hashtags=None, utm_source: str | None = None,
                            utm_medium: str | None = None,
                            utm_campaign: str = "", utm_content: str = "") -> tuple[str, dict]:
    """Build the description using script-JSON fields when present
    (`title`, `description` body override, `hashtags`/`tags`,
    `source_url`/`url`, `source_label`, `utm_source`/...). Explicit
    arguments win over script values. Returns (text, info) where info has
    the resolved url (with UTM), tags and title used."""
    import json
    try:
        d = json.loads(Path(script_json).read_text(encoding="utf-8"))
    except Exception:
        d = {}
    if not isinstance(d, dict):
        d = {}
    eff_title = title if title is not None else str(d.get("title") or "")
    body = str(d.get("description") or "").strip()
    if not body:
        parts = [str(s.get("narration") or s.get("spoken_narration") or "").strip()
                 for s in (d.get("scenes") or [])]
        body = "\n".join(p for p in parts if p)
    eff_url = url or str(d.get("source_url") or d.get("url") or "")
    eff_label = source_label or str(d.get("source_label") or "")
    eff_tags = hashtags if hashtags is not None else (d.get("hashtags") or d.get("tags"))
    eff_source = utm_source if utm_source is not None else str(d.get("utm_source") or "youtube")
    eff_medium = utm_medium if utm_medium is not None else str(d.get("utm_medium") or "shorts")
    eff_campaign = utm_campaign or str(d.get("utm_campaign") or "")
    eff_content = utm_content or str(d.get("utm_content") or "")
    text = make_description(eff_title, body, eff_url, eff_label, eff_tags,
                            eff_source, eff_medium, eff_campaign, eff_content)
    info = {"title": eff_title,
            "url": add_utm(eff_url, eff_source, eff_medium, eff_campaign, eff_content),
            "hashtags": normalize_hashtags(eff_tags)}
    return text, info
