"""CLI: rich-shorts {compose|enhance} ..."""
from __future__ import annotations

import argparse
import json
import sys

from . import enrich


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="rich-shorts")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("enhance", help="add captions/hook/CTA/progress to a rendered short")
    p.add_argument("--input", required=True); p.add_argument("--script", required=True)
    p.add_argument("--out", required=True); p.add_argument("--font", default=None)
    p.add_argument("--source-url", default=""); p.add_argument("--source-label", default="")
    p.add_argument("--no-loudnorm", action="store_true")
    p.add_argument("--format", choices=["mp4", "webm"], default="mp4",
                   help="webm(VP9/Opus)はElectron等のアプリ内プレイヤー互換用")

    p = sub.add_parser("compose", help="compose a rich short from bg + voice + BGM + script")
    p.add_argument("--bg", required=True); p.add_argument("--voice", required=True)
    p.add_argument("--bgm", required=True); p.add_argument("--script", required=True)
    p.add_argument("--out", required=True); p.add_argument("--font", default=None)
    p.add_argument("--source-url", default=""); p.add_argument("--source-label", default="")
    p.add_argument("--width", type=int, default=1080); p.add_argument("--height", type=int, default=1920)
    p.add_argument("--format", choices=["mp4", "webm"], default="mp4")

    args = ap.parse_args(argv)
    if args.cmd == "enhance":
        res = enrich.enhance(args.input, args.script, args.out, args.font,
                             args.source_url, args.source_label, loudnorm=not args.no_loudnorm,
                             fmt=args.format)
    else:
        res = enrich.compose(args.bg, args.voice, args.bgm, args.script, args.out, args.font,
                             args.source_url, args.source_label, args.width, args.height,
                             fmt=args.format)
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
