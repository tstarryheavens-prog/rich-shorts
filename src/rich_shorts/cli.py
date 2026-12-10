"""CLI: rich-shorts {compose|enhance} ..."""
from __future__ import annotations

import argparse
import json
import sys

from . import accent, enrich


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="rich-shorts")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("enhance", help="add captions/hook/CTA/progress to a rendered short")
    p.add_argument("--input", required=True); p.add_argument("--script", required=True)
    p.add_argument("--out", required=True); p.add_argument("--font", default=None)
    p.add_argument("--source-url", default=""); p.add_argument("--source-label", default="")
    p.add_argument("--no-loudnorm", action="store_true")
    p.add_argument("--no-burn-captions", action="store_true",
                   help="ASS字幕を焼かない（吹き出し等が既に焼かれている生成器出力用。二重表示回避）")
    p.add_argument("--no-burn-overlays", action="store_true",
                   help="フック表示とCTAエンドカードを焼かない（既焼きデザインがある生成器出力用）")
    p.add_argument("--format", choices=["mp4", "webm"], default="mp4",
                   help="webm(VP9/Opus)はElectron等のアプリ内プレイヤー互換用")
    p.add_argument("--cta-seconds", type=float, default=None,
                   help="CTAエンドカード秒数（既定: 縦2.5 / 横8）")
    p.add_argument("--karaoke", action="store_true",
                   help="単語単位カラオケ字幕（ASS \\kf）で読まれている語をハイライト")
    p.add_argument("--word-timings", default=None,
                   help="TTSタイムスタンプJSONのパス（指定で --karaoke が有効化される）")
    p.add_argument("--punch-in", action="store_true",
                   help="シーン境界でパンチインズーム＋クロスフェード（既定OFF。台本JSONの punch_in:true でも可）")
    p.add_argument("--punch-zoom", type=float, default=0.12,
                   help="パンチインズーム量（既定0.12=12%%）")
    p.add_argument("--crossfade-seconds", type=float, default=0.30,
                   help="クロスフェード秒数（既定0.30、0で無効）")

    p = sub.add_parser("compose", help="compose a rich short from bg + voice + BGM + script")
    p.add_argument("--bg", required=True); p.add_argument("--voice", required=True)
    p.add_argument("--bgm", required=True); p.add_argument("--script", required=True)
    p.add_argument("--out", required=True); p.add_argument("--font", default=None)
    p.add_argument("--source-url", default=""); p.add_argument("--source-label", default="")
    p.add_argument("--width", type=int, default=1080); p.add_argument("--height", type=int, default=1920)
    p.add_argument("--format", choices=["mp4", "webm"], default="mp4")
    p.add_argument("--cta-seconds", type=float, default=None)
    p.add_argument("--karaoke", action="store_true",
                   help="単語単位カラオケ字幕（ASS \\kf）で読まれている語をハイライト")
    p.add_argument("--word-timings", default=None,
                   help="TTSタイムスタンプJSONのパス（指定で --karaoke が有効化される）")
    p.add_argument("--punch-in", action="store_true",
                   help="シーン境界でパンチインズーム＋クロスフェード（既定OFF。台本JSONの punch_in:true でも可）")
    p.add_argument("--punch-zoom", type=float, default=0.12,
                   help="パンチインズーム量（既定0.12=12%%）")
    p.add_argument("--crossfade-seconds", type=float, default=0.30,
                   help="クロスフェード秒数（既定0.30、0で無効）")

    p = sub.add_parser("accent-check", help="detect mid-phrase pitch drops in a voice wav")
    p.add_argument("--voice", required=True)
    p.add_argument("--script", required=True, help="script JSON with scenes[].narration")

    args = ap.parse_args(argv)
    if args.cmd == "accent-check":
        _title, scenes = enrich.load_scenes(args.script)
        texts = [str(s.get("narration") or s.get("spoken_narration") or "") for s in scenes]
        print(json.dumps(accent.check_voice(args.voice, texts), ensure_ascii=False, indent=1))
        return 0

    if args.cmd == "enhance":
        res = enrich.enhance(args.input, args.script, args.out, args.font,
                             args.source_url, args.source_label, loudnorm=not args.no_loudnorm,
                             fmt=args.format, cta_sec=args.cta_seconds,
                             burn_captions=not args.no_burn_captions,
                             burn_overlays=not args.no_burn_overlays,
                             karaoke=args.karaoke, word_timings=args.word_timings,
                             punch_in=args.punch_in, punch_zoom=args.punch_zoom,
                             crossfade_sec=args.crossfade_seconds)
    else:
        res = enrich.compose(args.bg, args.voice, args.bgm, args.script, args.out, args.font,
                             args.source_url, args.source_label, args.width, args.height,
                             fmt=args.format, cta_sec=args.cta_seconds,
                             karaoke=args.karaoke, word_timings=args.word_timings,
                             punch_in=args.punch_in, punch_zoom=args.punch_zoom,
                             crossfade_sec=args.crossfade_seconds)
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
