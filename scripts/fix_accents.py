#!/usr/bin/env python3
"""Auto-fix pathological pitch drops in TTS narration, sentence by sentence.

For each sentence: synthesize, detect strong mid-phrase pitch drops
(accent.check_voice), try fix variants (comma after the flagged bunsetsu,
pronunciation-dict reading), re-measure, and keep the variant with the
lowest drop score. Concatenates the winning takes into one voice wav.

Requires edge-tts (pip install edge-tts). Pronunciation overrides can be
supplied with --fixes fixes.json ({"電気代": "でんきだい", ...}); the
SmartAILife pronunciation_dict.json is used automatically if present.

Usage:
  python3 scripts/fix_accents.py --script script.json --out voice.wav \
      [--voice ja-JP-NanamiNeural --pitch +0Hz --rate +25%] [--report report.json]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from rich_shorts import accent, captions  # noqa: E402

CANDIDATE_DICTS = [
    Path.home() / "apps/SmartAILife/tools/voice_engine/pronunciation_dict.json",
]


def load_dict(extra: str | None) -> dict[str, str]:
    d: dict[str, str] = {}
    for p in CANDIDATE_DICTS:
        if p.exists():
            try:
                d.update(json.loads(p.read_text(encoding="utf-8")))
            except Exception:
                pass
    if extra:
        d.update(json.loads(Path(extra).read_text(encoding="utf-8")))
    return d


def score(rep: dict) -> float:
    s = 0.0
    for d in rep["drops"]:
        if not d.get("sentence_final"):
            s += (1.0 - d["ratio"]) + 0.5
    return s


def candidate_unit(sentence: str, drop: dict, rep: dict) -> tuple[int, str] | None:
    t0, t1 = rep["voiced_span"]
    if t1 <= t0:
        return None
    mid = (drop["start"] + drop["end"]) / 2
    pos = int((mid - t0) / (t1 - t0) * len(sentence))
    units = captions.tokenize_units(sentence)
    acc = 0
    for i, u in enumerate(units):
        if acc <= pos < acc + len(u):
            return i, u
        acc += len(u)
    return None


async def synth_one(text: str, voice: str, pitch: str, rate: str, out_mp3: Path) -> Path:
    import edge_tts
    comm = edge_tts.Communicate(text, voice, pitch=pitch, rate=rate)
    await comm.save(str(out_mp3))
    wav = out_mp3.with_suffix(".wav")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(out_mp3),
                    "-ar", "24000", "-ac", "1", str(wav)], check=True)
    return wav


async def fix_sentence(sentence: str, ctx: dict, work: Path, idx: int) -> tuple[Path, dict]:
    pron = ctx["pron"]
    base_text = accent.apply_fixes(sentence, ctx["fixes"])
    variants: list[tuple[str, str]] = [("original", base_text)]
    wav0 = await synth_one(base_text, ctx["voice"], ctx["pitch"], ctx["rate"], work / f"s{idx}.mp3")
    rep0 = accent.check_voice(str(wav0), [sentence])
    drops = [d for d in rep0["drops"] if not d.get("sentence_final")]
    tried = [("original", score(rep0), wav0)]
    if drops:
        cand = candidate_unit(sentence, drops[0], rep0)
        if cand:
            ui, unit = cand
            units = captions.tokenize_units(sentence)
            # variant: comma after the flagged bunsetsu
            v = list(units); v.insert(ui + 1, "、")
            variants.append(("comma", accent.apply_fixes("".join(v), ctx["fixes"])))
            # variant: pronunciation-dict reading for the flagged unit
            surface = unit.strip("、。！？")
            if surface in pron:
                v2 = list(units); v2[ui] = pron[surface]
                variants.append(("reading", accent.apply_fixes("".join(v2), ctx["fixes"])))
    for name, text in variants[1:]:
        wav = await synth_one(text, ctx["voice"], ctx["pitch"], ctx["rate"], work / f"s{idx}_{name}.mp3")
        rep = accent.check_voice(str(wav), [sentence])
        tried.append((name, score(rep), wav))
    tried.sort(key=lambda x: x[1])
    best_name, best_score, best_wav = tried[0]
    orig = next(t for t in tried if t[0] == "original")
    if best_name != "original" and orig[1] - best_score < 0.5:
        best_name, best_score, best_wav = orig  # marginal gain: keep the natural take
    info = {"sentence": sentence, "chosen": best_name, "score_before": tried[0][1] if False else None,
            "scores": {n: round(s, 3) for n, s, _ in tried},
            "drops_before": len(drops)}
    # score_before = original variant's score
    info["score_before"] = next(s for n, s, _ in tried if n == "original")
    return best_wav, info


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--voice", default="ja-JP-NanamiNeural")
    ap.add_argument("--pitch", default="+0Hz")
    ap.add_argument("--rate", default="+25%")
    ap.add_argument("--fixes", default=None, help="extra pronunciation overrides JSON")
    ap.add_argument("--report", default=None)
    ap.add_argument("--gap", type=float, default=0.6)
    args = ap.parse_args()

    try:
        import edge_tts  # noqa: F401
    except ImportError:
        print("edge-tts が必要です: pip install edge-tts", file=sys.stderr)
        return 2

    script = json.loads(Path(args.script).read_text(encoding="utf-8"))
    sentences: list[str] = []
    for sc in script.get("scenes", []):
        text = str(sc.get("narration") or sc.get("spoken_narration") or "")
        sentences += [s for s in __import__("re").split(r"(?<=[。！？])", text) if s]
    fixes: dict[str, str] = {}
    if args.fixes:
        fixes = json.loads(Path(args.fixes).read_text(encoding="utf-8"))
    ctx = {"voice": args.voice, "pitch": args.pitch, "rate": args.rate,
           "fixes": fixes, "pron": load_dict(args.fixes)}
    work = Path(args.out).parent / "_accent_work"
    work.mkdir(parents=True, exist_ok=True)

    wavs, infos = [], []
    for i, sent in enumerate(sentences):
        wav, info = await fix_sentence(sent.strip(), ctx, work, i)
        wavs.append(wav); infos.append(info)
        print(f"[{i}] {info['chosen']} score {info['score_before']} -> {info['scores'][info['chosen']]} drops={info['drops_before']} :: {sent[:40]}")

    # concat with gaps
    listfile = work / "concat.txt"
    lines = []
    for i, wav in enumerate(wavs):
        lines.append(f"file '{wav}'")
        if i < len(wavs) - 1:
            sil = work / f"gap{i}.wav"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                            "anullsrc=r=24000:cl=mono", "-t", str(args.gap), str(sil)], check=True)
            lines.append(f"file '{sil}'")
    listfile.write_text("\n".join(lines), encoding="utf-8")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
                    "-i", str(listfile), "-ar", "24000", "-ac", "1", args.out], check=True)
    report = {"sentences": infos}
    if args.report:
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"wrote {args.out} ({len(sentences)} sentences)")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
