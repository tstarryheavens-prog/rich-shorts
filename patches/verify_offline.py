#!/usr/bin/env python3
"""Offline verification of patches/0001-rich-shorts-integration.patch.

Runs the *real* SmartAILife shorts_generator (copied into a scratch tree;
the original is never modified) on one script, three ways, with a stub
``edge_tts`` (local sine wav -- no network, no paid API):

  baseline : unpatched generator.py
  off      : patched generator.py, RICH_SHORTS_INTEGRATION unset
  on       : patched generator.py, RICH_SHORTS_INTEGRATION=1

Numeric comparison (printed as JSON and written to VERIFICATION.json in
the workdir):
  - off vs baseline: probe equality (codec/size/fps/pix_fmt/sample-rate/
    channels/duration), decoded video+audio framehash equality, frame
    MAE (full frame and top strip), volumedetect stats.
  - on vs off: same metrics, expecting a real difference only from the
    rich-shorts post-pass (progress bar, 48kHz re-encode).

Usage:
  python3 patches/verify_offline.py [--workdir DIR]
      [--generator PATH] [--patch PATH] [--keep]

Defaults: generator=/home/miner/apps/SmartAILife/tools/shorts_generator/
generator.py, patch=<this file's dir>/0001-rich-shorts-integration.patch,
workdir=~/.hermes/cache/scratch/v9-verify-<timestamp> (kept only with
--keep; otherwise removed on success).
Exit code 0 iff OFF is equivalent to baseline AND ON differs as expected.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
RICH_SRC = HERE.parent / "src"
DEFAULT_GENERATOR = Path("/home/miner/apps/SmartAILife/tools/shorts_generator/generator.py")

EDGE_TTS_STUB = '''
"""Offline edge_tts stub: writes a 1.0s sine tone instead of calling the network."""
import subprocess


class Communicate:
    def __init__(self, text, voice, pitch=None, rate=None):
        self.text = text

    async def save(self, path):
        subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi",
             "-i", "sine=frequency=440:sample_rate=44100:duration=1.0",
             "-ac", "1", "-ar", "44100", path],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
'''

RUNNER = '''
import json, sys
sys.path.insert(0, ".")
import generator

out = generator.generate_shorts(sys.argv[1], voice_preset="nanami", bgm_path=None)
print("RETURNED:" + out)
'''

# One generator-format script (narration -> cleaner -> spoken_narration).
SCRIPT = {
    "id": "v9verify",
    "title": "検証用台本 V9",
    "lab": "smartailife",
    "scenes": [
        {"badge": "POINT", "header": "一つ目の確認",
         "card_title": "検証ポイント1",
         "card_points": ["オフラインで生成する", "数値で比較する"],
         "narration": "一つ目のシーンです。オフラインで生成します。"},
        {"badge": "POINT", "header": "二つ目の確認",
         "card_title": "検証ポイント2",
         "card_points": ["同等性を測る", "差分を記録する"],
         "narration": "二つ目のシーンです。同等性を数値で測ります。"},
    ],
}


def run(cmd, cwd=None, env=None, timeout=600):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                       timeout=timeout)
    return r


def build_tree(workdir: Path, name: str, generator_src: Path, gen_dir: Path,
               patch_file: Path | None) -> Path:
    """Create <workdir>/<name>/ mimicking a shorts_generator checkout."""
    root = workdir / name
    sg = root / "tools" / "shorts_generator"
    sg.mkdir(parents=True)
    shutil.copy2(generator_src, sg / "generator.py")
    if patch_file is not None:
        r = run(["git", "apply", str(patch_file)], cwd=root)
        if r.returncode != 0:
            r = run(["patch", "-p1", "-i", str(patch_file)], cwd=root)
        assert r.returncode == 0, f"patch failed for {name}: {r.stdout} {r.stderr}"
    # siblings the generator imports / reads at runtime
    cleaner = gen_dir / "yomiyasu_cleaner.py"
    if cleaner.exists():
        shutil.copy2(cleaner, sg / "yomiyasu_cleaner.py")
    (sg / "edge_tts.py").write_text(EDGE_TTS_STUB, encoding="utf-8")
    (sg / "runner.py").write_text(RUNNER, encoding="utf-8")
    (sg / "assets").mkdir()
    for se in ("beep.wav", "impact.wav"):
        run(["ffmpeg", "-y", "-f", "lavfi",
             "-i", "sine=frequency=880:sample_rate=44100:duration=0.2",
             "-ac", "1", str(sg / "assets" / se)], timeout=60)
    fonts = gen_dir / "fonts"
    if fonts.is_dir():
        os.symlink(fonts, sg / "fonts")
    (sg / "script.json").write_text(json.dumps(SCRIPT, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    (sg / "temp").mkdir(exist_ok=True)
    (sg / "output").mkdir(exist_ok=True)
    return sg


def generate(sg: Path, env_extra: dict) -> dict:
    env = dict(os.environ)
    env.pop("RICH_SHORTS_INTEGRATION", None)
    env["SHORTS_ALLOW_NO_BGM"] = "1"          # no theme lookup / no BGM file needed
    env["RICH_SHORTS_PATH"] = str(RICH_SRC)
    env["PYTHONPATH"] = str(sg)
    env.update(env_extra)
    r = run([sys.executable, "runner.py", "script.json"], cwd=str(sg), env=env)
    m = re.search(r"^RETURNED:(.*)$", r.stdout, re.M)
    if r.returncode != 0 or not m:
        raise RuntimeError(
            f"generation failed in {sg}:\nSTDOUT:\n{r.stdout[-3000:]}\n"
            f"STDERR:\n{r.stderr[-3000:]}")
    return {"returned": m.group(1).strip(), "stdout_tail": r.stdout[-800:]}


def probe(path: Path) -> dict:
    out = run(["ffprobe", "-v", "error", "-show_entries",
               "stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,"
               "pix_fmt,sample_rate,channels",
               "-show_entries", "format=duration,size",
               "-of", "json", str(path)]).stdout
    d = json.loads(out)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"streams": d.get("streams", []), "format": d.get("format", {}),
            "bytes": path.stat().st_size, "sha256": sha}


def framehashes(path: Path, stream: str) -> list[str]:
    out = run(["ffmpeg", "-v", "error", "-i", str(path), "-map", stream,
               "-f", "framehash", "-"]).stdout
    hashes = []
    for line in out.splitlines():
        parts = line.rsplit(",", 1)
        if len(parts) == 2 and len(parts[1].strip()) >= 32:
            hashes.append(parts[1].strip())
    return hashes


def frame_mae(a: Path, b: Path, t: float, top_rows: int | None = None) -> float:
    """Mean absolute difference of gray frames at time t (a vs b)."""
    frames = []
    for p in (a, b):
        r = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(p),
             "-frames:v", "1", "-vf", "format=gray", "-f", "rawvideo", "-"],
            capture_output=True, timeout=120)
        frames.append(r.stdout)
    fa, fb = frames
    if not fa or len(fa) != len(fb):
        return -1.0
    # width is probed by caller context: derive row length from probe of a
    w = probe(a)["streams"][0]["width"]
    if top_rows is not None:
        fa, fb = fa[: w * top_rows], fb[: w * top_rows]
    n = min(len(fa), len(fb))
    return sum(abs(fa[i] - fb[i]) for i in range(n)) / max(1, n)


def volumedetect(path: Path) -> dict:
    r = run(["ffmpeg", "-v", "info", "-i", str(path), "-map", "0:a",
             "-af", "volumedetect", "-f", "null", "-"], timeout=120)
    out = {}
    for k in ("mean_volume", "max_volume"):
        m = re.search(rf"{k}: (-?[\d.]+) dB", r.stderr)
        out[k] = float(m.group(1)) if m else None
    return out


def summarize(path: Path) -> dict:
    p = probe(path)
    return {
        "file": str(path), "bytes": p["bytes"], "sha256": p["sha256"],
        "duration_s": round(float(p["format"].get("duration", 0)), 3),
        "streams": [{k: s.get(k) for k in
                     ("codec_type", "codec_name", "width", "height",
                      "avg_frame_rate", "pix_fmt", "sample_rate", "channels")}
                    for s in p["streams"]],
        "video_framehash_count": len(framehashes(path, "0:v")),
        "audio_framehash_count": len(framehashes(path, "0:a")),
        "video_framehash_md5": hashlib.md5(
            "\n".join(framehashes(path, "0:v")).encode()).hexdigest(),
        "audio_framehash_md5": hashlib.md5(
            "\n".join(framehashes(path, "0:a")).encode()).hexdigest(),
        "volume": volumedetect(path),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--generator", default=str(DEFAULT_GENERATOR))
    ap.add_argument("--patch", default=str(HERE / "0001-rich-shorts-integration.patch"))
    ap.add_argument("--workdir", default=None)
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()

    generator_src = Path(args.generator)
    patch_file = Path(args.patch)
    assert generator_src.exists(), f"generator not found: {generator_src}"
    assert patch_file.exists(), f"patch not found: {patch_file}"
    workdir = Path(args.workdir) if args.workdir else Path(
        os.path.expanduser(f"~/.hermes/cache/scratch/v9-verify-{int(time.time())}"))
    workdir.mkdir(parents=True, exist_ok=True)
    gen_dir = generator_src.parent

    trees = {
        "baseline": build_tree(workdir, "baseline", generator_src, gen_dir, None),
        "off": build_tree(workdir, "off", generator_src, gen_dir, patch_file),
        "on": build_tree(workdir, "on", generator_src, gen_dir, patch_file),
    }

    results = {}
    results["baseline"] = generate(trees["baseline"], {})
    results["off"] = generate(trees["off"], {})  # env unset -> OFF
    results["on"] = generate(trees["on"], {"RICH_SHORTS_INTEGRATION": "1"})

    def out_mp4(returned: str) -> Path:
        p = Path(returned)
        return p if p.is_absolute() else (trees["baseline"] / p)

    base_p = out_mp4(results["baseline"]["returned"])
    off_p = out_mp4(results["off"]["returned"])
    on_p = out_mp4(results["on"]["returned"])
    for label, p in (("baseline", base_p), ("off", off_p), ("on", on_p)):
        assert p.exists(), f"{label} output missing: {p} (returned={results[label]['returned']})"

    summ = {k: summarize(p) for k, p in
            (("baseline", base_p), ("off", off_p), ("on", on_p))}

    def mae_pair(a: Path, b: Path) -> dict:
        return {
            "t0.5_full": round(frame_mae(a, b, 0.5), 4),
            "t0.5_top20rows": round(frame_mae(a, b, 0.5, top_rows=20), 4),
            "t1.7_full": round(frame_mae(a, b, 1.7), 4),
            "t1.7_top20rows": round(frame_mae(a, b, 1.7, top_rows=20), 4),
        }

    report = {
        "generator": str(generator_src),
        "generator_sha256": hashlib.sha256(generator_src.read_bytes()).hexdigest(),
        "patch": str(patch_file),
        "script_id": SCRIPT["id"],
        "returned": {k: v["returned"] for k, v in results.items()},
        "summary": summ,
        "off_vs_baseline": {
            **mae_pair(base_p, off_p),
            "video_framehash_equal": summ["off"]["video_framehash_md5"] == summ["baseline"]["video_framehash_md5"],
            "audio_framehash_equal": summ["off"]["audio_framehash_md5"] == summ["baseline"]["audio_framehash_md5"],
            "probe_streams_equal": summ["off"]["streams"] == summ["baseline"]["streams"],
            "duration_delta_s": round(abs(summ["off"]["duration_s"] - summ["baseline"]["duration_s"]), 3),
            "mean_volume_delta_db": (None if None in (summ["off"]["volume"]["mean_volume"],
                                                      summ["baseline"]["volume"]["mean_volume"])
                                     else round(abs(summ["off"]["volume"]["mean_volume"]
                                                    - summ["baseline"]["volume"]["mean_volume"]), 4)),
        },
        "on_vs_off": {
            **mae_pair(off_p, on_p),
            "video_framehash_equal": summ["on"]["video_framehash_md5"] == summ["off"]["video_framehash_md5"],
            "probe_streams_equal": summ["on"]["streams"] == summ["off"]["streams"],
            "duration_delta_s": round(abs(summ["on"]["duration_s"] - summ["off"]["duration_s"]), 3),
            "bytes_delta": summ["on"]["bytes"] - summ["off"]["bytes"],
        },
    }

    ovb = report["off_vs_baseline"]
    off_equiv = (ovb["video_framehash_equal"] and ovb["audio_framehash_equal"]
                 and summ["off"]["video_framehash_count"] > 0
                 and summ["off"]["audio_framehash_count"] > 0
                 and ovb["probe_streams_equal"]
                 and (ovb["duration_delta_s"] if ovb["duration_delta_s"] is not None else 999) <= 0.05
                 and ovb["t0.5_full"] == 0.0 and ovb["t1.7_full"] == 0.0)
    on_differs = (not report["on_vs_off"]["video_framehash_equal"]
                  and report["on_vs_off"]["t1.7_top20rows"] > 1.0)
    report["verdict"] = {"off_equivalent_to_baseline": bool(off_equiv),
                         "on_differs_from_off": bool(on_differs)}
    (workdir / "VERIFICATION.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    ok = off_equiv and on_differs
    if not args.keep and ok:
        shutil.rmtree(workdir, ignore_errors=True)
    else:
        print(f"workdir kept: {workdir}", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
