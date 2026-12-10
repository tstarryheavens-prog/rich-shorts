"""Rich Shorts enrichment: timed captions, progress bar, hook & CTA overlays,
sidechain-ducked BGM, scene-pop SFX, loudnorm. Stdlib + ffmpeg only.

Two modes:
- compose: background (video/image) + voice wav + BGM loop + script.json -> rich mp4
- enhance: existing rendered mp4 + script.json -> rich mp4 (video overlays + loudnorm)
"""
from __future__ import annotations

import json
import math
import os
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

from . import captions as cap

FONT_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansJP-Bold.otf",
]
QUOTE = "#'"  # sentinel to keep filtergraph quoting simple


def find_font(explicit: str | None = None) -> str:
    if explicit:
        return explicit
    env = os.environ.get("RICH_SHORTS_FONT")
    if env:
        return env
    bundled = Path(__file__).resolve().parents[2] / "assets" / "fonts" / "ZenMaruGothic-Bold.ttf"
    if bundled.exists():
        return str(bundled)
    for c in FONT_CANDIDATES:
        if Path(c).exists():
            return c
    raise FileNotFoundError("No caption font found (bundled Zen Maru Gothic missing); pass --font")


def font_family_for(font_path: str) -> str:
    """ASS font family name matching a font file (libass resolves via fontconfig)."""
    name = Path(font_path).name
    if "ZenMaru" in name:
        return "Zen Maru Gothic"
    if "NotoSansCJK" in name:
        return "Noto Sans CJK JP"
    if "NotoSansJP" in name:
        return "Noto Sans JP"
    return "Sans"


def load_scenes(script_path: str) -> tuple[str, list[dict]]:
    d = json.loads(Path(script_path).read_text(encoding="utf-8"))
    scenes = d.get("scenes") or []
    title = d.get("title") or ""
    return title, scenes


def resolve_karaoke(karaoke: bool, word_timings, script_json: str):
    """Resolve karaoke mode + timings for enhance/compose.

    Precedence: explicit word_timings argument (list/dict of TTS timings,
    or a JSON file path) > timings embedded in the script JSON
    (top-level word_timings/wordTimestamps/karaoke_timings) > script
    `"karaoke": true` / --karaoke flag with estimated spans.
    Returns (enabled, timings_or_None)."""
    if word_timings is not None:
        if isinstance(word_timings, (str, os.PathLike)):
            timings = cap.load_word_timings(str(word_timings))
        else:
            timings = cap.normalize_word_timings(word_timings)
        return True, (timings or None)
    try:
        d = json.loads(Path(script_json).read_text(encoding="utf-8"))
    except Exception:
        d = {}
    if isinstance(d, dict):
        for key in ("word_timings", "wordTimestamps", "karaoke_timings"):
            if d.get(key) is not None:
                timings = cap.normalize_word_timings(d[key])
                return True, (timings or None)
        if d.get("karaoke"):
            karaoke = True
    return bool(karaoke), None


def resolve_caption_style(caption_style, karaoke, word_timings, script_json: str):
    """Resolve the effective caption style for enhance/compose.

    ``caption_style=None`` keeps the legacy karaoke/word_timings
    resolution. ``"classic"`` forces non-karaoke captions (word_timings
    ignored); ``"karaoke"`` forces per-phrase \\\\kf sweeps (timings from
    the argument or script, else width-proportional estimates).
    Returns (karaoke_on, timings_or_None, style_label).
    """
    if caption_style is None:
        on, timings = resolve_karaoke(karaoke, word_timings, script_json)
        return on, timings, ("karaoke" if on else "classic")
    style = str(caption_style).strip()
    if style == "classic":
        return False, None, "classic"
    if style == "karaoke":
        _on, timings = resolve_karaoke(True, word_timings, script_json)
        return True, timings, "karaoke"
    raise ValueError(f"未知の字幕スタイル {caption_style!r}（有効: classic / karaoke）")


def resolve_scene_transitions(punch_in: bool, script_json: str) -> bool:
    """Scene-boundary punch-in + crossfade on/off.

    Explicit ``punch_in=True`` wins; otherwise a truthy ``punch_in`` /
    ``scene_transitions`` / ``scene_punch`` key in the script JSON enables
    it. Default False keeps the pre-existing chains byte-for-byte."""
    if punch_in:
        return True
    try:
        d = json.loads(Path(script_json).read_text(encoding="utf-8"))
    except Exception:
        return False
    if isinstance(d, dict):
        return any(bool(d.get(k)) for k in ("punch_in", "scene_transitions", "scene_punch"))
    return False


def resolve_platform_safe_zone(safe_zone, script_json: str, width: int, height: int):
    """Resolve the V10 platform safe zone for enhance/compose.

    Precedence: explicit ``safe_zone`` argument (preset name / SafeZone /
    margins dict; ``"none"`` forces off) > script top-level
    ``safe_zone`` / ``safezone`` / ``platform`` > None. Presets are
    portrait-only (see captions.effective_safe_zone). Returns
    (canonical_name_or_None, SafeZone_or_None, pixel_margins_or_None).
    """
    value = safe_zone
    if value is None:
        try:
            d = json.loads(Path(script_json).read_text(encoding="utf-8"))
        except Exception:
            d = {}
        if isinstance(d, dict):
            for key in ("safe_zone", "safezone", "platform"):
                if d.get(key) is not None:
                    value = d[key]
                    break
    zone = cap.effective_safe_zone(value, width, height)
    if zone is None:
        return None, None, None
    return zone.name, zone, zone.margins(width, height)


def valid_transition_boundaries(boundaries, dur: float, crossfade_sec: float) -> list[float]:
    """Boundaries safely inside the video: the crossfade dip (centred on the
    boundary) must fit, and near-duplicate boundaries are merged."""
    half = max(0.0, crossfade_sec) / 2.0
    out: list[float] = []
    for b in sorted(float(x) for x in boundaries):
        if not (half + 0.05 < b < dur - 0.25):
            continue
        if out and b - out[-1] < 0.6:
            continue
        out.append(round(b, 3))
    return out


def _probe_fps(path: str, default: float = 30.0) -> float:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=r_frame_rate,avg_frame_rate",
             "-of", "csv=p=0", path], capture_output=True, text=True, check=True).stdout.strip()
        for rate in out.split(","):
            rate = rate.strip()
            if "/" in rate:
                num, den = rate.split("/", 1)
                den_f = float(den)
                if den_f and float(num) > 0:
                    return float(num) / den_f
            elif rate and float(rate) > 0:
                return float(rate)
    except Exception:
        pass
    return default


def _transition_chain(width: int, height: int, fps: float, boundaries: list[float],
                      punch_zoom: float = 0.12, crossfade_sec: float = 0.30,
                      ramp_sec: float = 0.12, settle_sec: float = 0.9) -> str:
    """Filter fragment (no link labels) for scene-boundary transitions.

    Punch-in: zoompan centred zoom ramps 1 -> 1+punch_zoom over ramp_sec
    after each boundary, then eases back to 1.0 over settle_sec (the
    expression is a sum of per-boundary pulses in output-frame units).
    Crossfade: a multiplicative dip factor (1 outside, 0 at the boundary,
    linear in/out over crossfade_sec) applied per-plane via geq. Chained
    fade=t=out/t=in cannot do this on one stream (the out fade discards the
    picture, the in fade then has nothing to fade back in -- verified by
    render) and a true xfade needs per-scene source clips, which
    enhance/compose do not have; the dip is the single-stream equivalent.
    Returns empty string when there is nothing to do (punch_zoom<=0, no crossfade
    and/or no valid boundaries), leaving the old chain untouched.
    """
    if not boundaries:
        return ""
    punch_zoom = max(0.0, punch_zoom)
    crossfade_sec = max(0.0, crossfade_sec)
    if punch_zoom <= 0 and crossfade_sec <= 0:
        return ""
    parts: list[str] = []
    if punch_zoom > 0:
        fps = fps if fps and fps > 0 else 30.0
        ramp = max(1, round(ramp_sec * fps))
        total = max(ramp + 1, round(settle_sec * fps))
        terms = []
        for b in boundaries:
            bf = round(b * fps)
            terms.append(
                f"if(between(on,{bf},{bf + ramp - 1}),"
                f"(on-{bf})/{max(ramp - 1, 1)},"
                f"if(between(on,{bf + ramp},{bf + total}),"
                f"1-(on-{bf + ramp})/{max(total - ramp, 1)},0))")
        z = f"1+{punch_zoom:.4f}*(" + "+".join(terms) + ")"
        parts.append(
            f"scale={width * 2}:{height * 2}:flags=lanczos,"
            f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            f":d=1:fps={fps:.3f}:s={width}x{height}")
    if crossfade_sec > 0:
        half = crossfade_sec / 2.0
        factors = []
        for b in boundaries:
            a = max(0.0, b - half)
            factors.append(
                f"if(between(T,{a:.3f},{b:.3f}),1-(T-{a:.3f})/{half:.3f},"
                f"if(between(T,{b:.3f},{b + half:.3f}),(T-{b:.3f})/{half:.3f},1))")
        f = "*".join(f"({x})" for x in factors)
        parts.append("format=yuv420p")
        parts.append(
            f"geq=lum='lum(X,Y)*({f})'"
            f":cb='128+(cb(X,Y)-128)*({f})'"
            f":cr='128+(cr(X,Y)-128)*({f})':interpolation=nearest")
    parts.append("format=yuv420p")
    return ",".join(parts)


def _esc_filter_path(p: str) -> str:
    return p.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def _video_chain(width: int, height: int, dur: float, ass_name: str,
                 hook_title: str, cta_label: str, cta_url: str,
                 hook_end: float = 2.0, cta_sec: float = 2.5,
                 burn_captions: bool = True, burn_overlays: bool = True,
                 safe_zone=None) -> str:
    """Video filterchain (label [vout]) operating on [0:v]. Runs in cwd with local files.

    burn_captions=False omits the ASS subtitles filter (for inputs that
    already have captions baked in, e.g. shorts_generator cards).
    burn_overlays=False omits the burned hook text and CTA end card.
    The progress bar is drawn in both cases.

    safe_zone (V10, default None = pre-V10 layout exactly): preset name /
    SafeZone / margins dict for shorts/tiktok/reels. When resolved, the
    hook drops below the platform top bar (top margin + h*0.06), and hook /
    CTA text is auto-fitted and centred within the safe width (left..right
    rail) instead of 92% of the full frame. CTA y positions (h*0.42/0.52)
    already sit inside every preset's safe band, so they are unchanged.
    """
    zone = cap.effective_safe_zone(safe_zone, width, height)
    zm = zone.margins(width, height) if zone is not None else None
    fit_w = float(zm["safe_width"]) if zm is not None else width * 0.92
    fs_hook = max(34, width // 9)
    fs_cta = max(30, width // 13)
    fs_url = max(20, width // 24)
    # auto-fit: shrink so the whole string fits the available width
    # (92% of frame by default, the safe width under a V10 preset)
    def _fit(fs: int, text: str) -> int:
        units = sum(1.0 if ord(c) > 255 else 0.58 for c in text) or 1.0
        return max(16, min(fs, int(fit_w / units)))
    fs_hook = _fit(fs_hook, hook_title)
    fs_cta = _fit(fs_cta, cta_label)
    fs_url = _fit(fs_url, cta_url)
    cta_start = max(0.0, dur - cta_sec)
    chain = [f"subtitles={ass_name}"] if burn_captions else []
    # progress bar: drawbox w/h expressions are evaluated once, so use
    # cumulative segments gated by enable='gte(t,start)' instead.
    segs = 20
    bar_h = max(6, height // 240)
    bar_y = 0 if height >= width else height - bar_h  # top for portrait, bottom for long-form
    for i in range(segs):
        seg_w = width / segs
        x0 = i * seg_w
        chain.append(
            f"drawbox=x={x0:.1f}:y={bar_y}:w={seg_w - 2:.1f}:h={bar_h}:color=0xFFD166:t=fill"
            f":enable='gte(t,{i * dur / segs:.3f})'"
        )
    if burn_overlays and hook_title:
        if zm is not None:
            hook_x = f"{zm['left']}+({zm['safe_width']}-text_w)/2"
            hook_y = f"h*{zone.top + 0.06:.3f}-56*max(0,1-t/0.5)"
        else:
            hook_x, hook_y = "(w-text_w)/2", "h*0.16-56*max(0,1-t/0.5)"
        chain.append(
            f"drawtext=fontfile={_esc_filter_path(FONT[0])}:textfile=hook.txt"
            f":fontsize={fs_hook}:fontcolor=white:borderw=4:bordercolor=black@0.65"
            f":x={hook_x}:y='{hook_y}'"
            f":alpha='if(lt(t,{hook_end - 0.5}),1,if(lt(t,{hook_end}),({hook_end}-t)/0.5,0))'"
        )
    if burn_overlays and (cta_label or cta_url):
        chain.append(
            f"drawbox=x=0:y=0:w=iw:h=ih:color=black@0.55:t=fill:enable='between(t,{cta_start:.3f},{dur:.3f})'"
        )
        cta_x = f"{zm['left']}+({zm['safe_width']}-text_w)/2" if zm is not None else "(w-text_w)/2"
        if cta_label:
            chain.append(
                f"drawtext=fontfile={_esc_filter_path(FONT[0])}:textfile=cta_label.txt"
                f":fontsize={fs_cta}:fontcolor=white:borderw=3:bordercolor=black@0.6"
                f":x={cta_x}:y=h*0.42:enable='between(t,{cta_start:.3f},{dur:.3f})'"
            )
        if cta_url:
            chain.append(
                f"drawtext=fontfile={_esc_filter_path(FONT[0])}:textfile=cta_url.txt"
                f":fontsize={fs_url}:fontcolor=0xFFD166:borderw=2:bordercolor=black@0.6"
                f":x={cta_x}:y=h*0.52:enable='between(t,{cta_start:.3f},{dur:.3f})'"
            )
    return ",".join(chain) + "[vout]"


def _clip_last_span(spans: list[tuple[float, float]], dur: float, cta_sec: float = 2.5):
    """Captions end before the CTA card so they never overlap it."""
    if not spans:
        return spans
    a, _b = spans[-1]
    return spans[:-1] + [(a, max(a + 0.5, dur - cta_sec))]


FONT: list[str] = [""]


def _run(cmd: list[str], cwd: str) -> None:
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed:\n{' '.join(cmd)}\n{r.stderr[-3000:]}")


def _write_pops(path: str, duration: float, boundaries: list[float], sr: int = 44100) -> None:
    frames = bytearray()
    blip_len = int(0.09 * sr)
    blip = []
    for i in range(blip_len):
        t = i / sr
        env = math.exp(-t * 28)
        val = int(0.22 * env * math.sin(2 * math.pi * (880 - 2200 * t) * t) * 32767)
        blip.append(struct.pack("<h", val))
    total = int(duration * sr)
    buf = bytearray(b"\x00\x00" * total)
    for b in boundaries:
        start = int(b * sr) * 2
        for i, fr in enumerate(blip):
            pos = start + i * 2
            if pos + 2 <= len(buf):
                cur = struct.unpack("<h", buf[pos:pos + 2])[0]
                add = struct.unpack("<h", fr)[0]
                v = max(-32767, min(32767, cur + add))
                buf[pos:pos + 2] = struct.pack("<h", v)
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(bytes(buf))


def _prepare_tmp(workdir: str, font: str, hook: str, cta_label: str, cta_url: str) -> None:
    FONT[0] = font
    for name, text in [("hook.txt", hook), ("cta_label.txt", cta_label), ("cta_url.txt", cta_url)]:
        Path(workdir, name).write_text(text or " ", encoding="utf-8")


def _encode_args(fmt: str) -> list[str]:
    if fmt == "webm":
        return ["-c:v", "libvpx-vp9", "-b:v", "0", "-crf", "30", "-pix_fmt", "yuv420p",
                "-deadline", "good", "-cpu-used", "2", "-row-mt", "1",
                "-c:a", "libopus", "-b:a", "128k", "-ar", "48000", "-ac", "2"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart"]


def _sibling(out_mp4: str, suffix: str) -> str:
    p = Path(out_mp4)
    return str(p.with_name(p.stem + suffix))


def _publish_artifacts(out_mp4: str, script_json: str, scenes: list[dict],
                       spans, font: str, source_url: str, source_label: str,
                       cta_sec: float, *, srt: bool = False,
                       thumbnail: bool = False, thumbnail_path: str | None = None,
                       thumbnail_title: str | None = None,
                       description: bool = False, description_path: str | None = None,
                       hashtags=None, utm_source: str | None = None,
                       utm_medium: str | None = None,
                       utm_campaign: str = "", utm_content: str = "",
                       srt_spans=None) -> dict:
    """Emit V7 publish artifacts next to the rendered video. Called only
    after a successful render, so the thumbnail is taken from the finished
    output. Sibling defaults: <out>.srt, <out>_thumb.jpg,
    <out>.description.txt."""
    from . import publish as pub
    result: dict = {}
    if srt:
        srt_path = str(Path(out_mp4).with_suffix(".srt"))
        eff_spans = srt_spans if srt_spans is not None else spans
        cap.make_srt(srt_path, scenes, eff_spans)
        cues = cap.srt_text(scenes, eff_spans).count(" --> ")
        result.update({"srt": srt_path, "srt_cues": cues})
    else:
        result.update({"srt": None, "srt_cues": 0})
    if thumbnail:
        script_title, _ = load_scenes(script_json)
        thumb_path = thumbnail_path or _sibling(out_mp4, "_thumb.jpg")
        info = pub.make_thumbnail(
            out_mp4, thumb_path,
            title=thumbnail_title if thumbnail_title is not None else script_title,
            font=font, spans=list(spans), avoid_tail_sec=cta_sec)
        result.update({"thumbnail": thumb_path,
                       "thumbnail_time": info["time"],
                       "thumbnail_score": info["score"],
                       "thumbnail_candidates": info["candidates"]})
    else:
        result.update({"thumbnail": None, "thumbnail_time": None,
                       "thumbnail_score": None, "thumbnail_candidates": []})
    if description:
        desc_path = description_path or _sibling(out_mp4, ".description.txt")
        text, dinfo = pub.description_from_script(
            script_json, url=source_url, source_label=source_label,
            hashtags=hashtags, utm_source=utm_source, utm_medium=utm_medium,
            utm_campaign=utm_campaign, utm_content=utm_content)
        Path(desc_path).parent.mkdir(parents=True, exist_ok=True)
        Path(desc_path).write_text(text, encoding="utf-8")
        result.update({"description": desc_path,
                       "description_url": dinfo["url"],
                       "hashtags": dinfo["hashtags"]})
    else:
        result.update({"description": None, "description_url": "",
                       "hashtags": []})
    return result


def enhance(input_mp4: str, script_json: str, out_mp4: str, font: str | None = None,
            source_url: str = "", source_label: str = "", loudnorm: bool = True,
            fmt: str = "mp4", cta_sec: float | None = None,
            burn_captions: bool = True, burn_overlays: bool = True,
            karaoke: bool = False, word_timings=None,
            punch_in: bool = False, punch_zoom: float = 0.12,
            crossfade_sec: float = 0.30,
            srt: bool = False, thumbnail: bool = False,
            thumbnail_path: str | None = None, thumbnail_title: str | None = None,
            description: bool = False, description_path: str | None = None,
            hashtags=None, utm_source: str | None = None,
            utm_medium: str | None = None,
            utm_campaign: str = "", utm_content: str = "",
            hook_text: str | None = None, caption_style: str | None = None,
            safe_zone=None) -> dict:
    """Enhance an existing rendered mp4.

    burn_captions=False: do not burn ASS captions (input already has
    captions baked in, e.g. shorts_generator output) -- no ASS is
    generated, so the returned ``caption_dialogues`` is 0.
    burn_overlays=False: do not burn the hook text / CTA end card.
    Loudnorm, the progress bar and the 48kHz/faststart encoding are
    unaffected by either flag. Defaults (True/True) keep the old behavior.

    karaoke=True: per-phrase \\kf highlight sweeps in the ASS (result
    ``karaoke``/``word_timing_count``). word_timings (raw TTS timestamp
    JSON shapes, or a JSON file path; top-level script values also work)
    supplies real times; without it spans are estimated by width
    proportion over the scene spans (``word_timing_count`` is then 0).

    punch_in=True (or script ``"punch_in": true``): at each scene
    boundary, a centred punch-in zoom (``punch_zoom``, default +12%,
    ramping in 0.12s and settling over 0.9s) plus a crossfade dip of
    ``crossfade_sec`` seconds (default 0.30). Default False keeps the
    previous chain exactly.

    V7 publish artifacts (all default off, beside the output video):
    ``srt=True`` writes a ``.srt`` sidecar with the caption timings;
    ``thumbnail=True`` exports the best frame (scene midpoints scored by
    sharpness, CTA tail avoided) with the script title burned in as
    ``<out>_thumb.jpg`` (``thumbnail_path``/``thumbnail_title`` override);
    ``description=True`` writes ``<out>.description.txt`` from the YouTube
    description template (UTM-tagged ``source_url``, hashtags from the
    argument or script ``hashtags``/``tags``). See ``rich_shorts.publish``.

    safe_zone (V10, default None): platform preset ``shorts`` / ``tiktok`` /
    ``reels`` (aliases accepted) or script ``"safe_zone"`` / ``"platform"``;
    reserves that platform's UI margins in captions (anchor/centre/width),
    hook (below the top bar, safe-centred) and CTA (safe-centred/fitted).
    Default None keeps the pre-V10 layout exactly. Result keys
    ``safe_zone`` / ``safe_margins`` report the resolved preset.
    """
    font = find_font(font)
    title, scenes = load_scenes(script_json)
    dur = cap.probe_duration(input_mp4)
    width, height = cap.probe_size(input_mp4)
    spans = cap.segment_times(scenes, dur)
    effective_cta = cta_sec if cta_sec is not None else (8.0 if width > height else 2.5)
    srt_spans = list(spans)  # unclipped: the .srt sidecar covers the full narration
    spans = _clip_last_span(spans, dur, effective_cta)
    caption_dialogues = 0
    karaoke_on, timings, caption_style_label = resolve_caption_style(
        caption_style, karaoke, word_timings, script_json)
    hook_title = title if hook_text is None else str(hook_text)
    punch_on = resolve_scene_transitions(punch_in, script_json)
    punch_zoom = min(0.5, max(0.0, punch_zoom))
    crossfade_sec = min(1.0, max(0.0, crossfade_sec))
    scene_bounds = [a for a, _ in spans[1:]]
    trans_bounds = (valid_transition_boundaries(scene_bounds, dur, crossfade_sec)
                    if punch_on else [])
    fps = _probe_fps(input_mp4) if punch_on and punch_zoom > 0 else 30.0
    sz_name, sz_zone, sz_margins = resolve_platform_safe_zone(
        safe_zone, script_json, width, height)
    with tempfile.TemporaryDirectory() as td:
        if burn_captions:
            ass_path = os.path.join(td, "captions.ass")
            cap.make_ass(ass_path, scenes, spans, width, height,
                         font_name=font_family_for(font),
                         karaoke=karaoke_on, word_timings=timings,
                         safe_zone=sz_zone)
            caption_dialogues = sum(
                1 for l in Path(ass_path).read_text(encoding="utf-8").splitlines()
                if l.startswith("Dialogue:"))
        _prepare_tmp(td, font, hook_title, source_label or title, source_url)
        vchain = _video_chain(width, height, dur, "captions.ass", hook_title,
                              source_label or title, source_url,
                              cta_sec=effective_cta,
                              burn_captions=burn_captions,
                              burn_overlays=burn_overlays, safe_zone=sz_zone)
        trans = (_transition_chain(width, height, fps, trans_bounds,
                                   punch_zoom, crossfade_sec) if punch_on else "")
        if trans:
            graph = (f"[0:v]{trans}[vsrc];\n[vsrc]{vchain};\n[0:a]loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
                     if loudnorm else
                     f"[0:v]{trans}[vsrc];\n[vsrc]{vchain};\n[0:a]anull[aout]")
        else:
            graph = f"[0:v]{vchain};\n[0:a]loudnorm=I=-14:TP=-1.5:LRA=11[aout]" if loudnorm else f"[0:v]{vchain};\n[0:a]anull[aout]"
        Path(td, "graph.txt").write_text(graph, encoding="utf-8")
        _run(["ffmpeg", "-y", "-i", os.path.abspath(input_mp4),
              "-filter_complex_script", "graph.txt",
              "-map", "[vout]", "-map", "[aout]",
              *_encode_args(fmt),
              os.path.abspath(out_mp4)], cwd=td)
    pub = _publish_artifacts(
        out_mp4, script_json, scenes, spans, font, source_url, source_label,
        effective_cta, srt=srt, thumbnail=thumbnail,
        thumbnail_path=thumbnail_path, thumbnail_title=thumbnail_title,
        description=description, description_path=description_path,
        hashtags=hashtags, utm_source=utm_source, utm_medium=utm_medium,
        utm_campaign=utm_campaign, utm_content=utm_content,
        srt_spans=srt_spans)
    return {"mode": "enhance", "duration": round(dur, 2), "scenes": len(scenes),
            "out": out_mp4, "burn_captions": burn_captions,
            "burn_overlays": burn_overlays,
            "caption_style": caption_style_label,
            "hook_text": hook_title,
            "safe_zone": sz_name,
            "safe_margins": sz_margins,
            "karaoke": bool(karaoke_on and burn_captions),
            "word_timing_count": len(timings) if timings else 0,
            "punch_in": bool(punch_on),
            "punch_zoom": punch_zoom if punch_on else 0.0,
            "crossfade_sec": crossfade_sec if punch_on else 0.0,
            "scene_boundaries": [round(b, 2) for b in scene_bounds],
            "transition_boundaries": trans_bounds,
            "caption_dialogues": caption_dialogues, **pub}


def compose(bg: str, voice_wav: str, bgm_wav: str, script_json: str, out_mp4: str,
            font: str | None = None, source_url: str = "", source_label: str = "",
            width: int = 1080, height: int = 1920, fps: int = 30, fmt: str = "mp4",
            cta_sec: float | None = None,
            karaoke: bool = False, word_timings=None,
            punch_in: bool = False, punch_zoom: float = 0.12,
            crossfade_sec: float = 0.30,
            srt: bool = False, thumbnail: bool = False,
            thumbnail_path: str | None = None, thumbnail_title: str | None = None,
            description: bool = False, description_path: str | None = None,
            hashtags=None, utm_source: str | None = None,
            utm_medium: str | None = None,
            utm_campaign: str = "", utm_content: str = "",
            hook_text: str | None = None, caption_style: str | None = None,
            safe_zone=None) -> dict:
    """Compose a rich short; V7 publish artifacts as in enhance()
    (all default off, emitted beside the output after rendering).
    safe_zone (V10) as in enhance(): default None keeps the old layout."""
    if cta_sec is None:
        cta_sec = 8.0 if width > height else 2.5  # long-form end card runs longer
    font = find_font(font)
    title, scenes = load_scenes(script_json)
    dur = cap.probe_duration(voice_wav) + 0.4
    import re as _re
    def _n_sentences(t: str) -> int:
        return max(1, len([s for s in _re.split(r"(?<=[。！？])", t) if s]))
    counts = [_n_sentences(str(s.get("narration") or s.get("spoken_narration") or "")) for s in scenes]
    spans = cap.segment_times(scenes, dur, voice_wav=voice_wav, expected_groups=sum(counts))
    srt_spans = list(spans)  # unclipped: the .srt sidecar covers the full narration
    spans = _clip_last_span(spans, dur, cta_sec)
    karaoke_on, timings, caption_style_label = resolve_caption_style(
        caption_style, karaoke, word_timings, script_json)
    hook_title = title if hook_text is None else str(hook_text)
    boundaries = [a for a, _ in spans[1:]]
    punch_on = resolve_scene_transitions(punch_in, script_json)
    punch_zoom = min(0.5, max(0.0, punch_zoom))
    crossfade_sec = min(1.0, max(0.0, crossfade_sec))
    trans_bounds = (valid_transition_boundaries(boundaries, dur, crossfade_sec)
                    if punch_on else [])
    sz_name, sz_zone, sz_margins = resolve_platform_safe_zone(
        safe_zone, script_json, width, height)
    is_image = bg.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
    with tempfile.TemporaryDirectory() as td:
        cap.make_ass(os.path.join(td, "captions.ass"), scenes, spans, width, height,
                     font_name=font_family_for(font), karaoke=karaoke_on,
                     word_timings=timings, safe_zone=sz_zone)
        _write_pops(os.path.join(td, "pops.wav"), dur, boundaries)
        _prepare_tmp(td, font, hook_title, source_label or title, source_url)
        zoom_expr = f"1+0.07*on/({fps}*{dur:.2f})"
        bgchain = (
            f"[0:v]scale={width*2}:{height*2}:force_original_aspect_ratio=increase,"
            f"crop={width*2}:{height*2},fps={fps},"
            f"zoompan=z='{zoom_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={width}x{height}[bg]"
            if is_image else
            f"[0:v]scale={width*2}:{height*2}:force_original_aspect_ratio=increase,"
            f"crop={width*2}:{height*2},fps={fps},"
            f"zoompan=z='{zoom_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={width}x{height}[bg]"
        )
        vchain = _video_chain(width, height, dur, "captions.ass", hook_title,
                              source_label or title, source_url, cta_sec=cta_sec,
                              safe_zone=sz_zone)
        trans = (_transition_chain(width, height, float(fps), trans_bounds,
                                   punch_zoom, crossfade_sec) if punch_on else "")
        if trans:
            bgchain = bgchain[:-len("[bg]")] + "[bgraw]"
        graph = ";\n".join([
            bgchain,
            *([f"[bgraw]{trans}[bg]"] if trans else []),
            f"[bg]{vchain}",
            "[1:a]asplit=2[voice][vkey]",
            f"[2:a]atrim=0:{dur:.3f},asetpts=N/SR/TB[bgm]",
            "[bgm][vkey]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=250:knee=6[duck]",
            "[voice][duck][3:a]amix=inputs=3:duration=first:dropout_transition=0:normalize=0[mix]",
            f"[mix]loudnorm=I=-14:TP=-1.5:LRA=11,alimiter=limit=0.95,"
            f"afade=t=in:st=0:d=0.3,afade=t=out:st={max(0.0, dur - 0.5):.3f}:d=0.5[aout]",
        ])
        Path(td, "graph.txt").write_text(graph, encoding="utf-8")
        bg_input = ["-loop", "1", "-i", os.path.abspath(bg)] if is_image else ["-stream_loop", "-1", "-i", os.path.abspath(bg)]
        _run(["ffmpeg", "-y", *bg_input,
              "-i", os.path.abspath(voice_wav),
              "-stream_loop", "-1", "-i", os.path.abspath(bgm_wav),
              "-i", os.path.join(td, "pops.wav"),
              "-filter_complex_script", "graph.txt",
              "-map", "[vout]", "-map", "[aout]",
              "-t", f"{dur:.3f}", *_encode_args(fmt),
              os.path.abspath(out_mp4)], cwd=td)
    pub = _publish_artifacts(
        out_mp4, script_json, scenes, spans, font, source_url, source_label,
        cta_sec, srt=srt, thumbnail=thumbnail,
        thumbnail_path=thumbnail_path, thumbnail_title=thumbnail_title,
        description=description, description_path=description_path,
        hashtags=hashtags, utm_source=utm_source, utm_medium=utm_medium,
        utm_campaign=utm_campaign, utm_content=utm_content,
        srt_spans=srt_spans)
    return {"mode": "compose", "duration": round(dur, 2), "scenes": len(scenes),
            "boundaries": [round(b, 2) for b in boundaries], "out": out_mp4,
            "caption_style": caption_style_label, "hook_text": hook_title,
            "safe_zone": sz_name, "safe_margins": sz_margins,
            "karaoke": bool(karaoke_on),
            "word_timing_count": len(timings) if timings else 0,
            "punch_in": bool(punch_on),
            "punch_zoom": punch_zoom if punch_on else 0.0,
            "crossfade_sec": crossfade_sec if punch_on else 0.0,
            "transition_boundaries": trans_bounds, **pub}
