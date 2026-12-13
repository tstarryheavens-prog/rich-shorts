"""CLI: rich-shorts {compose|enhance} ..."""
from __future__ import annotations

import argparse
import json
import sys

from . import accent, anime, captions as cap, enrich, publish as pub, variants as var


def _add_publish_args(p) -> None:
    p.add_argument("--srt", action="store_true",
                   help="レンダーと同時に .srt 側車ファイルを出力側に書き出す")
    p.add_argument("--thumbnail", action="store_true",
                   help="ベストフレーム＋タイトル焼き付けのサムネイルを書き出す")
    p.add_argument("--thumbnail-out", default=None, help="サムネイル出力先（既定: <out>_thumb.jpg）")
    p.add_argument("--thumbnail-title", default=None, help="サムネイルに焼くタイトル（既定: 台本title）")
    p.add_argument("--description", action="store_true",
                   help="UTM付きURL・ハッシュタグ入りの概要欄テンプレートを書き出す")
    p.add_argument("--description-out", default=None, help="概要欄出力先（既定: <out>.description.txt）")
    p.add_argument("--hashtags", default=None,
                   help="ハッシュタグ（カンマ/スペース区切り、例: '蓄電池,Shorts'）")
    p.add_argument("--hashtag", action="append", default=None,
                   help="ハッシュタグを1件追加（複数指定可）")
    p.add_argument("--utm-source", default=None, help="UTM utm_source（既定: youtube）")
    p.add_argument("--utm-medium", default=None, help="UTM utm_medium（既定: shorts）")
    p.add_argument("--utm-campaign", default="", help="UTM utm_campaign")
    p.add_argument("--utm-content", default="", help="UTM utm_content")


def _add_variant_args(p) -> None:
    p.add_argument("--hook-text", default=None,
                   help="フック表示文言を上書き（既定: 台本title）。A/Bの単体レンダー用")
    p.add_argument("--caption-style", choices=["classic", "karaoke"], default=None,
                   help="字幕スタイル（classic=通常 / karaoke=\\\\kfハイライト）。既定は --karaoke/台本解決")


def _add_safe_zone_arg(p) -> None:
    p.add_argument("--safe-zone", choices=["shorts", "tiktok", "reels", "none"],
                   default=None,
                   help="プラットフォーム別セーフゾーン（UI回避マージンを字幕・フック・CTAに反映）。"
                        "既定は台本 safe_zone/platform か無し（従来レイアウト）")


def _publish_kwargs(args) -> dict:
    tags = list(args.hashtag or [])
    if args.hashtags:
        tags = pub.normalize_hashtags(args.hashtags + " " + " ".join(tags)) if tags else args.hashtags
    return dict(srt=args.srt, thumbnail=args.thumbnail,
                thumbnail_path=args.thumbnail_out,
                thumbnail_title=args.thumbnail_title,
                description=args.description,
                description_path=args.description_out,
                hashtags=tags if tags else None,
                utm_source=args.utm_source, utm_medium=args.utm_medium,
                utm_campaign=args.utm_campaign, utm_content=args.utm_content)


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
    _add_publish_args(p)
    _add_variant_args(p)
    _add_safe_zone_arg(p)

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
    _add_publish_args(p)
    _add_variant_args(p)
    _add_safe_zone_arg(p)

    p = sub.add_parser("ab-variants",
                       help="同一台本から字幕スタイル2種×フック文言2種=4バリアントをレンダーし比較台帳へ1行ずつ記録")
    p.add_argument("--input", required=True); p.add_argument("--script", required=True)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--ledger", default=None,
                   help="台帳JSONL出力先（既定: <out-dir>/ab_ledger.jsonl。site-revenue-tools形式）")
    p.add_argument("--hook", action="append", default=None,
                   help="フック文言を1件追加（2件指定でA/Bを明示。未指定時は台本/導出）")
    p.add_argument("--font", default=None)
    p.add_argument("--source-url", default=""); p.add_argument("--source-label", default="")
    p.add_argument("--format", choices=["mp4", "webm"], default="mp4")
    p.add_argument("--no-loudnorm", action="store_true")
    p.add_argument("--cta-seconds", type=float, default=None)
    p.add_argument("--word-timings", default=None)
    _add_safe_zone_arg(p)

    p = sub.add_parser("ab-report",
                       help="site-revenue-tools形式のshorts-ab台帳をバリアント別に集計し表形式レポートで出力")
    p.add_argument("--ledger", action="append", required=True,
                   help="台帳JSONL（複数指定可。例: --ledger ab_ledger.jsonl --ledger ab2.jsonl）")
    p.add_argument("--out", default=None, help="レポート書き出し先（未指定時は標準出力のみ）")
    p.add_argument("--format", choices=["table", "json"], default="table",
                   help="table=Markdown表 / json=生集計JSON（既定table）")
    p.add_argument("--by", choices=["variant", "script"], default="variant",
                   help="tableの集計軸: variant=バリアント別（既定）/ script=台本×バリアント詳細（views等の他metric込み）。json時は全集計JSONを出力")

    p = sub.add_parser("anime", help="overlay Yopi-style animated chibi characters, speech bubbles and moving slides onto a rendered short")
    p.add_argument("--input", required=True); p.add_argument("--spec", required=True,
                   help="anime spec JSON (tracks/slides/duration/fps)")
    p.add_argument("--out", required=True)
    p.add_argument("--fps", type=int, default=24)

    p = sub.add_parser("accent-check", help="detect mid-phrase pitch drops in a voice wav")
    p.add_argument("--voice", required=True)
    p.add_argument("--script", required=True, help="script JSON with scenes[].narration")

    p = sub.add_parser("thumbnail", help="export best frame + burned title as a still image")
    p.add_argument("--input", required=True); p.add_argument("--out", required=True)
    p.add_argument("--title", default=""); p.add_argument("--script", default=None,
                   help="指定時はシーン中央候補と台本title（--title未指定時）を使う")
    p.add_argument("--at", type=float, default=None, help="固定フレーム時刻（秒）")
    p.add_argument("--font", default=None)
    p.add_argument("--width", type=int, default=None); p.add_argument("--height", type=int, default=None)

    p = sub.add_parser("srt", help="write a .srt sidecar from script + video duration")
    p.add_argument("--input", required=True); p.add_argument("--script", required=True)
    p.add_argument("--out", default=None, help="既定: 入力動画と同名の .srt")

    p = sub.add_parser("description", help="render the UTM/hashtag description template")
    p.add_argument("--script", required=True); p.add_argument("--out", default=None)
    p.add_argument("--source-url", default=""); p.add_argument("--source-label", default="")
    p.add_argument("--hashtags", default=None); p.add_argument("--hashtag", action="append", default=None)
    p.add_argument("--utm-source", default=None); p.add_argument("--utm-medium", default=None)
    p.add_argument("--utm-campaign", default=""); p.add_argument("--utm-content", default="")

    args = ap.parse_args(argv)
    if args.cmd == "ab-variants":
        res = var.enhance_variants(
            args.input, args.script, args.out_dir, ledger_path=args.ledger,
            hooks=args.hook, font=args.font, source_url=args.source_url,
            source_label=args.source_label, loudnorm=not args.no_loudnorm,
            fmt=args.format, cta_sec=args.cta_seconds,
            word_timings=args.word_timings, safe_zone=args.safe_zone)
        slim = {k: res[k] for k in ("script_id", "variant_count", "ledger", "ledger_lines")}
        slim["variants"] = [
            {"variant_id": v["variant_id"], "caption_style": v["caption_style"],
             "hook_label": v["hook_label"], "hook_text": v["hook_text"],
             "out": v["out"], "record": v["record"],
             "caption_dialogues": v["result"].get("caption_dialogues")}
            for v in res["variants"]]
        print(json.dumps(slim, ensure_ascii=False))
        return 0
    if args.cmd == "ab-report":
        report = var.ab_report(args.ledger)
        text = (json.dumps(report, ensure_ascii=False, indent=1)
                if args.format == "json" else var.format_ab_report(report, by=args.by))
        if args.out:
            from pathlib import Path as _P
            _P(args.out).parent.mkdir(parents=True, exist_ok=True)
            _P(args.out).write_text(text, encoding="utf-8")
        print(text, end="" if text.endswith("\n") else "\n")
        return 0
    if args.cmd == "thumbnail":
        title, spans = args.title, None
        if args.script:
            stitle, scenes = enrich.load_scenes(args.script)
            if not title:
                title = stitle
            spans = cap.segment_times(scenes, cap.probe_duration(args.input))
        res = pub.make_thumbnail(args.input, args.out, title=title, font=args.font,
                                 at=args.at, spans=spans,
                                 width=args.width, height=args.height)
        print(json.dumps(res, ensure_ascii=False))
        return 0
    if args.cmd == "srt":
        _t, scenes = enrich.load_scenes(args.script)
        dur = cap.probe_duration(args.input)
        spans = cap.segment_times(scenes, dur)
        from pathlib import Path as _P
        out = args.out or str(_P(args.input).with_suffix(".srt"))
        cap.make_srt(out, scenes, spans)
        print(json.dumps({"srt": out, "srt_cues": len([l for l in _P(out).read_text(encoding="utf-8").splitlines() if " --> " in l]),
                            "duration": round(dur, 2)}, ensure_ascii=False))
        return 0
    if args.cmd == "description":
        tags = list(args.hashtag or [])
        if args.hashtags:
            tags = pub.normalize_hashtags(args.hashtags + " " + " ".join(tags)) if tags else args.hashtags
        text, info = pub.description_from_script(
            args.script, url=args.source_url, source_label=args.source_label,
            hashtags=tags if tags else None, utm_source=args.utm_source,
            utm_medium=args.utm_medium, utm_campaign=args.utm_campaign,
            utm_content=args.utm_content)
        if args.out:
            from pathlib import Path as _P
            _P(args.out).write_text(text, encoding="utf-8")
        print(json.dumps({**info, "path": args.out, "text": text}, ensure_ascii=False))
        return 0
    if args.cmd == "anime":
        res = anime.apply_anime(args.input, args.spec, args.out, fps=args.fps)
        print(json.dumps(res, ensure_ascii=False))
        return 0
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
                             crossfade_sec=args.crossfade_seconds,
                             hook_text=args.hook_text, caption_style=args.caption_style,
                             safe_zone=args.safe_zone,
                             **_publish_kwargs(args))
    else:
        res = enrich.compose(args.bg, args.voice, args.bgm, args.script, args.out, args.font,
                             args.source_url, args.source_label, args.width, args.height,
                             fmt=args.format, cta_sec=args.cta_seconds,
                             karaoke=args.karaoke, word_timings=args.word_timings,
                             punch_in=args.punch_in, punch_zoom=args.punch_zoom,
                             crossfade_sec=args.crossfade_seconds,
                             hook_text=args.hook_text, caption_style=args.caption_style,
                             safe_zone=args.safe_zone,
                             **_publish_kwargs(args))
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
