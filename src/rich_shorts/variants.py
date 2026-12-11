"""A/B variants (V8): same script, 2 caption styles x 2 hook wordings.

``build_variants`` expands one script dict into 4 variant specs
(caption style x hook). ``enhance_variants`` renders each spec through
``enrich.enhance`` (``caption_style=`` / ``hook_text=``) and appends one
line per successfully rendered variant to a comparison ledger.

Ledger format matches site-revenue-tools' experiment ledger exactly --
one JSON object per line with only the keys
``ts, kind, name, metric, value, note`` (see that repo's
``src/site_revenue_tools/ledger.py``) -- so a rich-shorts ledger file can
be read/aggregated by that tool's ``load``/``summary`` unchanged, and a
later views/retention measurement can be appended with the same
``name`` (``<script_id>:<variant_id>``) under its own metric.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from . import captions as cap
from . import enrich

CAPTION_STYLES = ("classic", "karaoke")
HOOK_LABELS = ("A", "B")
LEDGER_KIND = "shorts-ab"
LEDGER_METRIC = "generated"


def script_id(script: dict) -> str:
    """Stable id of a script (title + scenes), 12 hex chars of sha256."""
    payload = {"title": script.get("title") or "",
               "scenes": script.get("scenes") or []}
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:12]


def _first_sentence(scenes: list[dict]) -> str:
    for s in scenes or []:
        text = re.sub(r"\s+", " ", str(
            s.get("narration") or s.get("spoken_narration") or "")).strip()
        if text:
            parts = [p.strip() for p in re.split(r"(?<=[。！？])", text) if p.strip()]
            return parts[0] if parts else text
    return ""


def _clean_pair(values, what: str) -> list[str]:
    out = [re.sub(r"\s+", " ", str(v)).strip() for v in values]
    out = [v for v in out if v]
    if len(out) < 2:
        raise ValueError(f"{what} は2件以上の文言が必要です: {values!r}")
    pair = out[:2]
    if pair[0] == pair[1]:
        raise ValueError(f"{what} は互いに異なる2件が必要です: {values!r}")
    return pair


def derive_hooks(script: dict, hooks=None) -> list[str]:
    """Two distinct hook wordings [A, B] for a script.

    Precedence: explicit ``hooks`` argument > script ``ab_hooks`` /
    ``hooks`` / ``hook_variants`` (list of >=2) > derived pair
    (A = title, B = first narration sentence; when those coincide,
    B = A with a question-style suffix so the pair stays distinct).
    """
    raw = hooks
    if raw is None and isinstance(script, dict):
        for key in ("ab_hooks", "hooks", "hook_variants"):
            if script.get(key):
                raw = script[key]
                break
    if raw is not None:
        if isinstance(raw, str):
            raw = [raw]
        return _clean_pair(list(raw), "hook")
    scenes = script.get("scenes") or [] if isinstance(script, dict) else []
    title = re.sub(r"\s+", " ", str(script.get("title") or "")).strip() \
        if isinstance(script, dict) else ""
    first = _first_sentence(scenes)
    hook_a = title or first
    if not hook_a:
        raise ValueError("台本に title も場面ナレーションも無いためフックを導出できません")
    if first and first != hook_a:
        hook_b = first
    else:
        core = hook_a.rstrip("。！？")
        hook_b = (core + "、本当どうなの？") if not hook_a.endswith("？") \
            else (core + "？ 本当？")
        if hook_b == hook_a:  # pragma: no cover - suffix guarantees difference
            hook_b = hook_a + "？"
    return [hook_a, hook_b]


def build_variants(script: dict, hooks=None, styles=None) -> list[dict]:
    """Cross caption styles x hooks into 4 variant specs for one script.

    Each spec: ``variant_id`` (``<style>-<hook label>``), ``caption_style``,
    ``hook_label`` (A/B), ``hook_text``, ``title``, ``script_id``.
    """
    if styles is None:
        styles = list(CAPTION_STYLES)
    else:
        styles = [str(s).strip() for s in styles]
    bad = [s for s in styles if s not in CAPTION_STYLES]
    if bad:
        raise ValueError(f"未知の字幕スタイル {bad!r}（有効: {list(CAPTION_STYLES)}）")
    if len(styles) < 2 or len(set(styles)) != len(styles):
        raise ValueError(f"字幕スタイルは2種の相異なる指定が必要です: {styles!r}")
    styles = styles[:2]
    pair = derive_hooks(script, hooks)
    sid = script_id(script)
    title = str(script.get("title") or "") if isinstance(script, dict) else ""
    specs: list[dict] = []
    for style in styles:
        for label, hook_text in zip(HOOK_LABELS, pair):
            specs.append({
                "variant_id": f"{style}-{label}",
                "caption_style": style,
                "hook_label": label,
                "hook_text": hook_text,
                "title": title,
                "script_id": sid,
            })
    return specs


def ledger_name(spec: dict) -> str:
    return f"{spec['script_id']}:{spec['variant_id']}"


def ledger_record(spec: dict, out: str | None = None, metric: str = LEDGER_METRIC,
                  value: float = 1.0, note_extra: str = "", ts: str | None = None) -> dict:
    """One site-revenue-tools ledger record (exactly its 6 keys, in order)."""
    note = (f"style={spec['caption_style']} hook={spec['hook_label']} "
            f"hook_text={spec['hook_text']} out={out or ''}")
    if note_extra:
        note += f" {note_extra}"
    return {
        "ts": ts or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "kind": LEDGER_KIND,
        "name": ledger_name(spec),
        "metric": metric,
        "value": float(value),
        "note": note,
    }


def append_ledger(path, records) -> list[dict]:
    """Append records (one JSON line each) to the ledger at ``path``."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    recs = list(records)
    with p.open("a", encoding="utf-8") as f:
        for rec in recs:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return recs


def write_variants_ledger(path, specs: list[dict], outs=None) -> list[dict]:
    """Append one generated-metric line per variant spec. Returns records."""
    outs = list(outs or [None] * len(specs))
    return append_ledger(path, [ledger_record(s, out=o) for s, o in zip(specs, outs)])


def load_ledger(path) -> list[dict]:
    """Read a ledger JSONL (tolerant, mirrors site-revenue-tools load)."""
    p = Path(path)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


def summary(path) -> list[dict]:
    """Aggregate per (kind, name, metric): n/mean/max/min/last.

    Mirrors site-revenue-tools ``ledger.summary`` so generated variants
    and later performance metrics (same name, other metric) aggregate
    the same way in both repos.
    """
    from collections import defaultdict
    groups: dict[tuple, list[float]] = defaultdict(list)
    for r in load_ledger(path):
        groups[(r.get("kind", ""), r.get("name", ""), r.get("metric", ""))] \
            .append(float(r.get("value", 0)))
    rows = []
    for (kind, name, metric), vals in sorted(groups.items()):
        rows.append({
            "kind": kind, "name": name, "metric": metric, "n": len(vals),
            "mean": round(sum(vals) / len(vals), 6), "max": max(vals),
            "min": min(vals), "last": vals[-1],
        })
    rows.sort(key=lambda r: (r["kind"], r["metric"], -r["mean"]))
    return rows


def parse_note(note) -> dict:
    """Parse the free-form ``note`` written by ``ledger_record``.

    Legacy notes may lack ``size=``; ``hook_text`` may contain spaces,
    so it is captured up to the following `` out=`` key (or end of
    string). Missing/unparsable values come back as ``None``.
    """
    text = str(note or "")
    out: dict = {"style": None, "hook": None, "hook_text": None,
                 "out": None, "dialogues": None, "duration": None, "size": None}
    m = re.search(r"(?:^|\s)style=(\S+)", text)
    if m:
        out["style"] = m.group(1)
    m = re.search(r"(?:^|\s)hook=(\S+)", text)
    if m:
        out["hook"] = m.group(1)
    m = re.search(r"hook_text=(.*)$", text)
    if m:
        rest = m.group(1)
        cut = re.search(r"\s+out=", rest)
        out["hook_text"] = rest[:cut.start()] if cut else rest
    m = re.search(r"(?:^|\s)out=(\S+)", text)
    if m:
        out["out"] = m.group(1) or None
    for key, pat in (("dialogues", r"dialogues=(\S+)"),
                     ("duration", r"duration=(\S+)"),
                     ("size", r"(?:^|\s)size=(\S+)")):
        m = re.search(pat, text)
        if m:
            try:
                v = float(m.group(1))
                out[key] = int(v) if key != "duration" and v == int(v) else v
            except ValueError:
                pass
    return out


def _num_stats(vals) -> dict:
    vals = [float(v) for v in vals if v is not None]
    if not vals:
        return {"n": 0, "mean": None, "min": None, "max": None}
    return {"n": len(vals), "mean": round(sum(vals) / len(vals), 6),
            "min": min(vals), "max": max(vals)}


def _split_name(name: str) -> tuple[str, str]:
    if ":" in (name or ""):
        sid, vid = name.split(":", 1)
        return sid, vid
    return "", (name or "")


def ab_report(paths) -> dict:
    """Aggregate ``shorts-ab`` ledger rows into a variant report.

    ``paths`` is one ledger path or a list of them (a missing file is
    treated as empty, mirroring ``load_ledger``). For each
    ``metric=generated`` row the duration/dialogues/size are taken
    from ``note`` when present, falling back to measuring the
    ``out=`` file (stat size + ffprobe duration) when it exists --
    so ledgers written before ``size=`` was recorded still report.
    Non-generated metrics (views, ...) are summarised per name under
    ``metrics`` on each script/variant row.
    """
    if isinstance(paths, (str, Path)):
        paths = [paths]
    records: list[dict] = []
    for p in paths or []:
        records.extend(load_ledger(p))
    gen: list[dict] = []
    other_metrics: dict[tuple, dict] = {}
    other_ts: dict[tuple, list] = {}
    for r in records:
        if r.get("kind") and r.get("kind") != LEDGER_KIND:
            continue
        sid, vid = _split_name(str(r.get("name") or ""))
        note = parse_note(r.get("note"))
        if not vid and note["style"] and note["hook"]:
            vid = f"{note['style']}-{note['hook']}"
        metric = str(r.get("metric") or "")
        if metric != LEDGER_METRIC:
            key = (sid, vid)
            other_metrics.setdefault(key, {}).setdefault(metric, []).append(
                float(r.get("value", 0) or 0))
            other_ts.setdefault(key, []).append(r.get("ts"))
            continue
        duration, size = note["duration"], note["size"]
        out_path = note["out"]
        if out_path and Path(out_path).is_file():
            if size is None:
                size = Path(out_path).stat().st_size
            if duration is None:
                try:
                    duration = round(float(cap.probe_duration(out_path)), 6)
                except Exception:
                    duration = None
        gen.append({"script_id": sid, "variant_id": vid or "(unknown)",
                    "style": note["style"], "hook": note["hook"],
                    "hook_text": note["hook_text"], "out": out_path,
                    "duration": duration, "size": size,
                    "dialogues": note["dialogues"], "ts": r.get("ts")})
    def _group(keyfn):
        groups: dict[tuple, list[dict]] = {}
        for g in gen:
            groups.setdefault(keyfn(g), []).append(g)
        # Names seen only under non-generated metrics (e.g. an
        # ``uploaded``/``views`` seed ledger with no ``generated``
        # anchor) still get a row, with generated=0.
        group_other_ts: dict[tuple, list] = {}
        for (sid, vid), tss in other_ts.items():
            gkey = keyfn({"script_id": sid, "variant_id": vid})
            groups.setdefault(gkey, [])
            group_other_ts.setdefault(gkey, []).extend(tss)
        rows = []
        for key in sorted(groups):
            items = groups[key]
            sid, vid = key if len(key) == 2 else ("", key[0])
            # For variant grouping, merge metrics of all scripts sharing it.
            if len(key) == 2:
                metrics_src = [other_metrics.get((sid, vid), {})]
                all_ts = [i["ts"] for i in items] or group_other_ts.get(key, [])
            else:
                metrics_src = [m for (s2, v2), m in other_metrics.items()
                               if v2 == vid]
                all_ts = [i["ts"] for i in items]
                if not all_ts:
                    for (s2, v2), tss in other_ts.items():
                        if v2 == vid:
                            all_ts.extend(tss)
            merged: dict[str, list] = {}
            for src in metrics_src:
                for m, vals in src.items():
                    merged.setdefault(m, []).extend(vals)
            metrics = {m: _num_stats(v) for m, v in merged.items()}
            rows.append({
                "script_id": sid, "variant_id": vid, "generated": len(items),
                "duration": _num_stats([i["duration"] for i in items]),
                "size": _num_stats([i["size"] for i in items]),
                "dialogues": _num_stats([i["dialogues"] for i in items]),
                "first_ts": all_ts[0] if all_ts else None,
                "last_ts": all_ts[-1] if all_ts else None,
                "styles": sorted({i["style"] for i in items if i["style"]}),
                "hooks": sorted({i["hook"] for i in items if i["hook"]}),
                "metrics": metrics,
            })
        return rows
    return {
        "ledgers": [str(p) for p in (paths or [])],
        "total_rows": len(records), "generated": len(gen),
        "by_variant": _group(lambda g: (g["variant_id"],)),
        "by_script_variant": _group(lambda g: (g["script_id"], g["variant_id"])),
        "records": gen,
    }


def _fmt_stat(s: dict, digits: int = 2) -> str:
    if not s.get("n"):
        return "-"
    return f"{s['mean']:.{digits}f} ({s['min']:.{digits}f}-{s['max']:.{digits}f}, n={s['n']})"


def _fmt_stat_g(s: dict) -> str:
    if not s.get("n"):
        return "-"
    return f"{s['mean']:g} ({s['min']:g}-{s['max']:g}, n={s['n']})"


def _cell(v) -> str:
    return str(v if v is not None else "-").replace("|", "/")


def format_ab_report(report: dict, by: str = "variant") -> str:
    """Render ``ab_report`` as a markdown table.

    ``by="variant"`` (default) renders the variant rollup;
    ``by="script"`` renders the per-script detail table
    (``by_script_variant``: script x variant, plus other metrics
    such as views summarised in a ``metrics`` column).
    """
    if by not in ("variant", "script"):
        raise ValueError(f"by must be 'variant' or 'script', got {by!r}")
    lines = [
        "# Shorts A/B variant report",
        "",
        f"- ledgers: {', '.join(report.get('ledgers') or []) or '-'}",
        f"- total_rows: {report.get('total_rows', 0)}",
        f"- generated: {report.get('generated', 0)}",
        f"- by: {by}",
        "",
    ]
    if by == "script":
        lines += [
            "| script | variant | generated | duration_s mean (min-max, n) | size_bytes mean (min-max, n) | dialogues mean (min-max, n) | metrics | last_ts |",
            "|---|---|---:|---|---|---|---|---|",
        ]
        for r in report.get("by_script_variant") or []:
            metrics = r.get("metrics") or {}
            mcell = "; ".join(
                f"{m}={_fmt_stat_g(metrics[m])}"
                for m in sorted(metrics)) or "-"
            lines.append(
                f"| {_cell(r.get('script_id') or '-')} | {_cell(r['variant_id'])} | {r['generated']} | "
                f"{_fmt_stat(r['duration'])} | {_fmt_stat(r['size'], 0)} | "
                f"{_fmt_stat(r['dialogues'], 1)} | {_cell(mcell)} | {r.get('last_ts') or '-'} |")
        return "\n".join(lines) + "\n"
    lines += [
        "| variant | generated | duration_s mean (min-max, n) | size_bytes mean (min-max, n) | dialogues mean (min-max, n) | last_ts |",
        "|---|---:|---|---|---|---|",
    ]
    for r in report.get("by_variant") or []:
        lines.append(
            f"| {r['variant_id']} | {r['generated']} | "
            f"{_fmt_stat(r['duration'])} | {_fmt_stat(r['size'], 0)} | "
            f"{_fmt_stat(r['dialogues'], 1)} | {r.get('last_ts') or '-'} |")
    return "\n".join(lines) + "\n"


def make_variant_ass(spec: dict, scenes: list[dict], spans, path: str,
                     width: int = 1080, height: int = 1920,
                     font_name: str = "Zen Maru Gothic", safe_zone=None) -> str:
    """Write the ASS captions for one variant (karaoke style gets \\\\kf)."""
    return cap.make_ass(path, scenes, spans, width, height, font_name=font_name,
                        karaoke=spec["caption_style"] == "karaoke",
                        safe_zone=safe_zone)


def enhance_variants(input_mp4: str, script_json: str, out_dir: str, ledger_path=None,
                     hooks=None, styles=None, font: str | None = None,
                     source_url: str = "", source_label: str = "",
                     loudnorm: bool = True, fmt: str = "mp4",
                     cta_sec: float | None = None, word_timings=None,
                     safe_zone=None) -> dict:
    """Render the 4 A/B variants (2 styles x 2 hooks) from one script.

    Outputs go to ``<out_dir>/<input stem>_<variant_id>.<fmt>``. After
    each successful render exactly one ledger line
    (``kind=shorts-ab``, ``metric=generated``, ``value=1.0``) is appended
    to ``ledger_path`` (default ``<out_dir>/ab_ledger.jsonl``); a failed
    render raises and appends nothing for that variant.
    """
    script = json.loads(Path(script_json).read_text(encoding="utf-8"))
    if not isinstance(script, dict):
        raise ValueError("台本JSONはオブジェクトである必要があります")
    specs = build_variants(script, hooks=hooks, styles=styles)
    outd = Path(out_dir)
    outd.mkdir(parents=True, exist_ok=True)
    ledger = Path(ledger_path) if ledger_path else outd / "ab_ledger.jsonl"
    stem = Path(input_mp4).stem
    rendered: list[dict] = []
    for spec in specs:
        out_path = outd / f"{stem}_{spec['variant_id']}.{fmt}"
        res = enrich.enhance(
            input_mp4, script_json, str(out_path), font,
            source_url, source_label, loudnorm=loudnorm, fmt=fmt,
            cta_sec=cta_sec, word_timings=word_timings,
            caption_style=spec["caption_style"], hook_text=spec["hook_text"],
            safe_zone=safe_zone)
        _size = out_path.stat().st_size if out_path.exists() else None
        rec = ledger_record(
            spec, out=str(out_path),
            note_extra=(f"dialogues={res.get('caption_dialogues')} "
                        f"duration={res.get('duration')} size={_size}"))
        append_ledger(ledger, [rec])
        rendered.append({**spec, "out": str(out_path), "record": rec, "result": res})
    return {
        "script_id": specs[0]["script_id"] if specs else "",
        "variant_count": len(rendered),
        "variants": rendered,
        "ledger": str(ledger),
        "ledger_lines": len(load_ledger(ledger)),
    }
