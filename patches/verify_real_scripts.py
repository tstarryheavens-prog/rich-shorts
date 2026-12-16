#!/usr/bin/env python3
"""実台本での shorts_generator 統合パッチ検証（BACKLOG「実台本検証」用）。

V9 の verify_offline.py はスタブ台本（2シーン・無BGM）で等価性を確認したに過ぎない。
本スクリプトは SmartAILife の**実台本**（4シーン・intro・実ラボBGM）で
baseline / OFF / ON をレンダリングし、画質・処理時間・サイズの実測表を作る。

目的: 「パッチを適用するか」の判断材料を出すこと。パッチ自体は実 generator に
適用しない（スクラップコピーにのみ適用）。edge_tts は正弦波スタブでネットワーク
依存を遮断（Veo 背景も未コピー＝通常背景にフォールバックし一貫させる）。

使い方:
    python3 patches/verify_real_scripts.py            # 既定3実台本
    python3 patches/verify_real_scripts.py --scripts a.json b.json c.json
    python3 patches/verify_real_scripts.py --keep     # 作業ツリーを残す
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATCH = os.path.join(REPO, "patches", "0001-rich-shorts-integration.patch")
GENERATOR = os.environ.get(
    "SMARTAILIFE_GENERATOR",
    "/home/miner/apps/SmartAILife/tools/shorts_generator/generator.py",
)
SCRIPTS_DIR = os.environ.get(
    "SMARTAILIFE_SCRIPTS_DIR",
    "/home/miner/apps/SmartAILife/tools/shorts_generator/scripts",
)
# 既定の実台本3本（別ラボ・4シーン・introあり）
DEFAULT_SCRIPTS = [
    "smartailife_smartailife-llm-20261209.json",
    "nanbyo_nanbyo_20261205_090532.json",
    "aichi-high_aichi-high_20261203_142158.json",
]


def run(cmd, env=None, cwd=None):
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=cwd)
    if r.returncode != 0:
        raise RuntimeError(f"command failed: {' '.join(cmd)}\n{r.stderr[-2000:]}")
    return r.stdout


def probe(path):
    out = run(["ffprobe", "-v", "error", "-print_format", "json",
               "-show_format", "-show_streams", path])
    return json.loads(out)


def framehashes(path, stream):
    """showinfo の checksum 列を返す（フレーム一致判定に使う）。showinfo は stderr 出力。
    stream は '0:v' / '0:a' 形式。"""
    r = subprocess.run(
        ["ffmpeg", "-i", path, "-map", stream, "-vf", "showinfo", "-f", "null", "-"],
        capture_output=True, text=True)
    hashes = []
    for line in r.stderr.splitlines():
        if "checksum:" in line:
            hashes.append(line.split("checksum:")[1].split()[0])
    return hashes


def _gray_frame(path, t):
    """t秒の1フレームをグレースケールrawで取得。"""
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", path,
         "-frames:v", "1", "-vf", "format=gray", "-f", "rawvideo", "-"],
        capture_output=True, check=True)
    return r.stdout


def frame_mae(a, b, t):
    """t秒の1フレームを両ファイルから抜き、平均絶対誤差を返す。"""
    fa = _gray_frame(a, t)
    fb = _gray_frame(b, t)
    n = min(len(fa), len(fb))
    if n == 0:
        return None
    return sum(abs(fa[i] - fb[i]) for i in range(n)) / n


def volumedetect(path):
    out = run(["ffmpeg", "-v", "info", "-i", path, "-af", "volumedetect",
               "-f", "null", "-"])
    mean = maxv = None
    for line in out.splitlines():
        if "mean_volume:" in line:
            mean = float(line.split(":")[-1].strip())
        if "max_volume:" in line:
            maxv = float(line.split(":")[-1].strip())
    return {"mean_volume": mean, "max_volume": maxv}


def summarize(path):
    info = probe(path)
    fmt = info.get("format", {})
    streams = info.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), {})
    a = next((s for s in streams if s.get("codec_type") == "audio"), {})
    return {
        "bytes": int(fmt.get("size", 0)),
        "duration_s": float(fmt.get("duration", 0)),
        "width": v.get("width"),
        "height": v.get("height"),
        "sample_rate": a.get("sample_rate"),
        "video_framehash_count": len(framehashes(path, "0:v")),
        "audio_framehash_count": len(framehashes(path, "0:a")),
        "volume": volumedetect(path),
    }


def build_tree(root, apply_patch):
    """スクラップツリーを組む。パッチパスが tools/shorts_generator/generator.py のため、
    generator 関連ファイルをそのサブディレクトリに配置する（test_integration_patch.py と同じ）。"""
    os.makedirs(root, exist_ok=True)
    sg = os.path.join(root, "tools", "shorts_generator")
    os.makedirs(sg, exist_ok=True)
    gen_dst = os.path.join(sg, "generator.py")
    shutil.copyfile(GENERATOR, gen_dst)
    shutil.copyfile(
        os.path.join(os.path.dirname(GENERATOR), "yomiyasu_cleaner.py"),
        os.path.join(sg, "yomiyasu_cleaner.py"),
    )
    # voice_scoring.py: generator が import する IrodoriTTS 採点モジュール（2026-12 以降）
    scoring_src = os.path.join(os.path.dirname(GENERATOR), "voice_scoring.py")
    if os.path.exists(scoring_src):
        shutil.copyfile(scoring_src, os.path.join(sg, "voice_scoring.py"))
    if apply_patch:
        run(["git", "apply", "--whitespace=nowarn", PATCH], cwd=root)
    # fonts（実フォント）を symlink
    font_src = os.path.join(os.path.dirname(GENERATOR), "fonts")
    if os.path.isdir(font_src):
        os.symlink(font_src, os.path.join(sg, "fonts"))
    # beep/impact は正弦波スタブ（実ファイルは不要・無音でよい）
    assets = os.path.join(sg, "assets")
    os.makedirs(assets, exist_ok=True)
    run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         "sine=frequency=880:duration=0.15", "-ar", "48000", "-ac", "2",
         os.path.join(assets, "beep.wav")])
    run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         "sine=frequency=220:duration=0.3", "-ar", "48000", "-ac", "2",
         os.path.join(assets, "impact.wav")])
    # edge_tts スタブ（ネットワーク依存を遮断）
    with open(os.path.join(sg, "edge_tts.py"), "w", encoding="utf-8") as f:
        f.write(
            "import asyncio\n"
            "class Communicate:\n"
            "    def __init__(self, text, voice, rate='+0%', volume='+0%', pitch=None):\n"
            "        self.text = text\n"
            "    async def save(self, outfile):\n"
            "        import subprocess\n"
            "        subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi',"
            "'-i','sine=frequency=440:duration=1.0','-ar','48000','-ac','2',"
            "outfile], check=True)\n"
        )
    return gen_dst


def generate(gen_dst, script_json, env_extra):
    env = dict(os.environ)
    env.update(env_extra)
    env["PYTHONPATH"] = REPO_SRC
    t0 = time.perf_counter()
    run(["python3", gen_dst, script_json], env=env)
    return time.perf_counter() - t0


REPO_SRC = os.path.join(REPO, "src")


def verify_one(script_path, workdir):
    """1実台本について baseline/off/on をレンダリングし実測表を作る。"""
    name = os.path.basename(script_path)
    stem = os.path.splitext(name)[0]
    # 台本ごとに独立した作業ツリー（複数台本を同一 workdir で回しても衝突しない）
    script_workdir = os.path.join(workdir, stem)
    results = {}
    for mode, apply_patch in (("baseline", False), ("off", True), ("on", True)):
        tree = os.path.join(script_workdir, mode)
        gen_dst = build_tree(tree, apply_patch)
        script_copy = os.path.join(tree, "script.json")
        shutil.copyfile(script_path, script_copy)
        env_extra = {"RICH_SHORTS_INTEGRATION": "1" if mode == "on" else "0"}
        elapsed = generate(gen_dst, script_copy, env_extra)
        out = os.path.join(tree, "tools", "shorts_generator", "output", f"{stem}.mp4")
        rich = os.path.join(tree, "tools", "shorts_generator", "output", f"{stem}_rich.mp4")
        target = rich if mode == "on" else out
        if not os.path.exists(target):
            raise RuntimeError(f"{mode}: 出力が見つからない: {target}")
        results[mode] = {
            "path": target,
            "summary": summarize(target),
            "render_seconds": round(elapsed, 2),
        }
    base = results["baseline"]["summary"]
    off = results["off"]["summary"]
    on = results["on"]["summary"]
    dur = base["duration_s"]
    # 画質比較（OFF==baseline であること、ON!=OFF であること）
    off_vs_base = {
        "frame_mae_mid": frame_mae(results["off"]["path"], results["baseline"]["path"], dur / 2),
        "video_framehash_equal": framehashes(results["off"]["path"], "0:v") == framehashes(results["baseline"]["path"], "0:v"),
    }
    on_vs_off = {
        "frame_mae_mid": frame_mae(results["on"]["path"], results["off"]["path"], dur / 2),
        "video_framehash_equal": framehashes(results["on"]["path"], "0:v") == framehashes(results["off"]["path"], "0:v"),
        "sample_rate_off": off["sample_rate"],
        "sample_rate_on": on["sample_rate"],
    }
    verdict = {
        "off_equivalent_to_baseline": off_vs_base["video_framehash_equal"] and (off_vs_base["frame_mae_mid"] == 0.0 or off_vs_base["frame_mae_mid"] is None),
        "on_differs_from_off": (on_vs_off["sample_rate_off"] != on_vs_off["sample_rate_on"]) or (on_vs_off["frame_mae_mid"] not in (0.0, None)) or (not on_vs_off["video_framehash_equal"]),
        "on_is_48khz": on["sample_rate"] == "48000",
    }
    return {
        "script": name,
        "baseline": results["baseline"],
        "off": results["off"],
        "on": results["on"],
        "off_vs_baseline": off_vs_base,
        "on_vs_off": on_vs_off,
        "verdict": verdict,
    }


def make_table(report):
    """判断材料となる実測表（Markdown）を作る。"""
    lines = []
    lines.append("| 台本 | 時間(s) | サイズ(MB) | 処理時間(s) base/off/on | OFF画質MAE | ON画質MAE | ON音声 | 判定 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for r in report["results"]:
        b, o, n = r["baseline"]["summary"], r["off"]["summary"], r["on"]["summary"]
        times = "/".join(f"{r[m]['render_seconds']:.1f}" for m in ("baseline", "off", "on"))
        size_mb = b["bytes"] / (1024 * 1024)
        v = r["verdict"]
        verdict = "OK" if (v["off_equivalent_to_baseline"] and v["on_differs_from_off"] and v["on_is_48khz"]) else "NG"
        lines.append(
            f"| {r['script']} | {b['duration_s']:.2f} | {size_mb:.2f} | {times} | "
            f"{r['off_vs_baseline']['frame_mae_mid']:.3f} | {r['on_vs_off']['frame_mae_mid']:.3f} | "
            f"{n['sample_rate']}Hz | {verdict} |"
        )
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scripts", nargs="*", default=None, help="実台本JSONのパス")
    ap.add_argument("--keep", action="store_true", help="作業ツリーを残す")
    ap.add_argument("--json-out", default=os.path.join(REPO, "patches", "real_verification.json"))
    ap.add_argument("--md-out", default=os.path.join(REPO, "patches", "REAL_VERIFICATION.md"))
    args = ap.parse_args()

    if args.scripts:
        script_paths = args.scripts
    else:
        script_paths = [os.path.join(SCRIPTS_DIR, s) for s in DEFAULT_SCRIPTS]
    missing = [p for p in script_paths if not os.path.exists(p)]
    if missing:
        print(f"WARNING: 台本が見つからない: {missing}", file=sys.stderr)
        script_paths = [p for p in script_paths if os.path.exists(p)]
    if not script_paths:
        print("ERROR: 検証する実台本がない", file=sys.stderr)
        return 2

    workdir = tempfile.mkdtemp(prefix="rich_shorts_real_")
    report = {"workdir": workdir, "results": []}
    try:
        for sp in script_paths:
            print(f"=== {os.path.basename(sp)} ===", file=sys.stderr)
            report["results"].append(verify_one(sp, workdir))
    finally:
        if not args.keep:
            shutil.rmtree(workdir, ignore_errors=True)

    with open(args.json_out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    table = make_table(report)
    md = "# 実台本検証（統合パッチ ON/OFF）\n\n"
    md += "V9スタブ検証に加え、SmartAILife実台本（4シーン・intro・実ラボBGM）で等価性・画質・処理時間・サイズを実測。\n\n"
    md += table + "\n\n"
    md += "## 判断\n\n"
    all_ok = all(r["verdict"]["off_equivalent_to_baseline"] and r["verdict"]["on_differs_from_off"] and r["verdict"]["on_is_48khz"] for r in report["results"])
    md += f"- 全台本で OFF==baseline・ON!=OFF・ON 48kHz: {'成立' if all_ok else '不成立'}\n"
    md += "- パッチは実 generator に未適用（判断材料のみ）。適用可否は本表を材料に人間が判断。\n"
    with open(args.md_out, "w", encoding="utf-8") as f:
        f.write(md)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print("\n" + table)
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())