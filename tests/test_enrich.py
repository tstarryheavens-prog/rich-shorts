import json
import math
import shutil
import struct
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path

from rich_shorts import accent
from rich_shorts import captions as cap
from rich_shorts import enrich

SR = 22050


def _wav(path: Path, samples: list[float]) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(b"".join(struct.pack("<h", max(-32767, min(32767, int(s * 32767)))) for s in samples))


def _voice(path: Path) -> None:
    total = int(6.0 * SR)
    s = [0.0] * total
    for a, b, f in [(0.3, 2.5, 220), (3.3, 5.6, 262)]:
        for i in range(int(a * SR), int(b * SR)):
            t = i / SR
            s[i] = 0.5 * math.sin(2 * math.pi * f * t) * (0.7 + 0.3 * math.sin(2 * math.pi * 3 * t))
    _wav(path, s)


def _bgm(path: Path) -> None:
    _wav(path, [0.12 * math.sin(2 * math.pi * 110 * (i / SR)) for i in range(int(6.0 * SR))])


def _probe_streams(p: Path) -> set[str]:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
                          "-of", "csv=p=0", str(p)], capture_output=True, text=True, check=True).stdout
    return set(out.split())


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg required")
class TestRichShorts(unittest.TestCase):
    def test_segmentation_fallback_and_voice(self):
        with tempfile.TemporaryDirectory() as td:
            v = Path(td) / "voice.wav"
            _voice(v)
            spans = cap.silence_spans(str(v))
            self.assertGreaterEqual(len(spans), 2)
            scenes = [{"narration": "一つ目です"}, {"narration": "二つ目です"}]
            times = cap.segment_times(scenes, 6.4, voice_wav=str(v))
            self.assertEqual(len(times), 2)
            self.assertLess(times[0][1], 4.5)  # first scene ends before second speech

    def test_ass_events_are_newline_separated_and_chunked(self):
        with tempfile.TemporaryDirectory() as td:
            p = str(Path(td) / "c.ass")
            scenes = [{"narration": "あ" * 90}, {"narration": "短い文"}]
            cap.make_ass(p, scenes, [(0.0, 10.0), (10.0, 20.0)], 540, 960)
            lines = Path(p).read_text(encoding="utf-8").splitlines()
            dialogues = [l for l in lines if l.startswith("Dialogue:")]
            # one sentence = one caption block: 90-char single "sentence" -> 1 event + short scene = 2
            self.assertEqual(len(dialogues), 2)
            self.assertTrue(all(l.count("Dialogue:") == 1 for l in dialogues))
            style = [l for l in lines if l.startswith("Style: Caption,")][0]
            self.assertEqual(int(style.split(",")[2]), 540 // 8)  # very big captions
            # emphasis + motion tags
            p2 = str(Path(td) / "c2.ass")
            cap.make_ass(p2, [{"narration": "これは「重要」です。80トークン超え。"}], [(0.0, 4.0)], 540, 960)
            ev = [l for l in Path(p2).read_text(encoding="utf-8").splitlines() if l.startswith("Dialogue:")][0]
            self.assertIn("\\move(", ev)
            self.assertIn("\\fad(", ev)
            self.assertIn("\\fscx115", ev)
            self.assertIn("\\fscx100\\fscy100)\\fs64}", ev)  # per-event size applied at line start
            self.assertIn("&H0000FFFF&", ev)   # yellow emphasis
            self.assertIn("\\fs80&", ev)       # emph size = int(64*1.25)=80
            # phrase-aware wrapping: quoted words and ASCII words never split
            units = cap.tokenize_units("キーワードは「蓄電池」と「DR」。東京都のアグリゲーターに登録するだけです。")
            wrapped = cap.wrap_units(units, 8)
            joined = "|".join(wrapped)
            self.assertIn("「蓄電池」", joined.replace("\n", ""))
            self.assertTrue(any("「蓄電池」" in l for l in wrapped))
            self.assertTrue(any("DR」" in l for l in wrapped))
            self.assertFalse(any(l.endswith("「蓄") or l.endswith("「D") for l in wrapped))
            # product names are never split across lines
            punits = cap.tokenize_units("Remo E2とRTX 4070 Ti SUPERを使う")
            plines = cap.wrap_units(punits, 7)
            self.assertTrue(any("Remo E2" in l for l in plines))
            self.assertTrue(any("RTX 4070 Ti SUPER" in l for l in plines))
            # number + katakana word is one unit: 3ステップ must not split                                         
            nunits = cap.tokenize_units("実践は3ステップです。")                                                   
            self.assertTrue(any("3ステップ" in u for u in nunits))
            # subject/object/auxiliary bunsetsu stay one unit: AIが / 〜できます / 〜です
            bunits = cap.tokenize_units("AIが蓄電池の充放電を自動で最適化できます。")
            self.assertTrue(any(u.startswith("AIが") for u in bunits))
            self.assertTrue(any("最適化できます" in u for u in bunits))
            self.assertTrue(any(u.endswith("できます。") for u in bunits))
            self.assertTrue(any("逆転できる" in u for u in cap.tokenize_units("電気代を逆転できる時代が来ます。")))
            # long sentence: per-event font size is clamped so widest line fits
            p3 = str(Path(td) / "c3.ass")
            cap.make_ass(p3, [{"narration": "Remo E2と蓄電池とアグリゲーター登録で収益と環境貢献を両立できます。"}],
                         [(0.0, 6.0)], 1080, 1920, font_name="Zen Maru Gothic")
            ev3 = [l for l in Path(p3).read_text(encoding="utf-8").splitlines() if l.startswith("Dialogue:")][0]
            import re as _re
            fs_used = int(_re.search(r"\\fscx100\\fscy100\)\\fs(\d+)", ev3).group(1))
            self.assertLessEqual(fs_used, 120)  # clamped from 135 so widest line fits frame width
            # 数文字だけ残る場合は前行に寄せる（孤児行にしない）
            scrap = cap.wrap_units(["あいうえおかき", "くけこ"], 8)
            self.assertEqual(scrap, ["あいうえおかきくけこ"])
            # 句読点は行頭に来ない
            punct = cap.wrap_units(["あいうえお", "、かきくけ"], 5)
            self.assertTrue(all(not l.startswith("、") for l in punct))
            self.assertEqual(punct, ["あいうえお、かきくけ"])
            # 助詞も行頭に来ない（前行へ寄せる）
            part = cap.wrap_units(["登録するだけ", "で、"], 7)
            self.assertEqual(part, ["登録するだけで、"])

    def test_font_family_mapping(self):
        self.assertEqual(enrich.font_family_for("/x/ZenMaruGothic-Bold.ttf"), "Zen Maru Gothic")
        self.assertEqual(enrich.font_family_for("/x/NotoSansCJK-Bold.ttc"), "Noto Sans CJK JP")
        self.assertEqual(enrich.font_family_for("/x/other.ttf"), "Sans")

    def test_accent_drop_detection(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            # 3s: 300Hz flat, then a 150Hz dip at 1.2-1.6s, back to 300Hz
            samples = []
            for i in range(int(3.0 * SR)):
                t = i / SR
                f = 150 if 1.2 <= t < 1.6 else 300
                samples.append(0.6 * math.sin(2 * math.pi * f * t))
            wav = d / "drop.wav"
            _wav(wav, samples)
            rep = accent.check_voice(str(wav), ["これはテストです。次の文です。"])
            self.assertTrue(rep["drops"], rep)
            rush = rep["drops"][0]
            self.assertTrue(1.0 <= rush["start"] <= 1.4, rush)
            self.assertLess(rush["ratio"], 0.62)
            # flat pitch -> no drops
            flat = d / "flat.wav"
            _wav(flat, [0.6 * math.sin(2 * math.pi * 300 * (i / SR)) for i in range(int(3.0 * SR))])
            rep2 = accent.check_voice(str(flat), ["平らな文です。"])
            self.assertEqual(rep2["drops"], [])
            # fix registry application
            self.assertEqual(accent.apply_fixes("電気代とDR", {"電気代": "でんきだい", "DR": "ディーアール"}),
                             "でんきだいとディーアール")

    def test_video_chain_burn_flags(self):
        # default: ASS subtitles + hook/CTA drawtext + CTA dim + progress bar
        enrich.FONT[0] = "/tmp/font.ttf"
        args = dict(width=540, height=960, dur=6.0, ass_name="captions.ass",
                    hook_title="フック", cta_label="出典", cta_url="https://example.com")
        chain = enrich._video_chain(**args)
        self.assertIn("subtitles=captions.ass", chain)
        self.assertIn("drawtext=", chain)
        self.assertIn("black@0.55", chain)  # CTA dim panel
        self.assertEqual(chain.count("color=0xFFD166:t=fill"), 20)  # progress segments
        # --no-burn-captions: no subtitles filter, overlays/progress remain
        chain = enrich._video_chain(**args, burn_captions=False)
        self.assertNotIn("subtitles=", chain)
        self.assertIn("drawtext=", chain)
        self.assertEqual(chain.count("color=0xFFD166:t=fill"), 20)
        # --no-burn-overlays: ASS remains, no hook/CTA text or dim panel
        chain = enrich._video_chain(**args, burn_overlays=False)
        self.assertIn("subtitles=captions.ass", chain)
        self.assertNotIn("drawtext=", chain)
        self.assertNotIn("black@0.55", chain)
        self.assertEqual(chain.count("color=0xFFD166:t=fill"), 20)
        # both off (already-baked generator output): progress bar only
        chain = enrich._video_chain(**args, burn_captions=False, burn_overlays=False)
        self.assertNotIn("subtitles=", chain)
        self.assertNotIn("drawtext=", chain)
        self.assertNotIn("black@0.55", chain)
        self.assertEqual(chain.count("drawbox="), 20)
        self.assertTrue(chain.endswith("[vout]"))

    def test_enhance_no_burn_captions_and_overlays(self):
        import contextlib
        import io as _io
        from rich_shorts import cli
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            inp = d / "in.mp4"
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                            "testsrc2=size=540x960:rate=30:duration=6",
                            "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", "-shortest", str(inp)],
                           check=True, capture_output=True)
            script = d / "script.json"
            script.write_text(json.dumps({
                "title": "既焼きテストのタイトル",
                "scenes": [{"narration": "一つ目の文です。"}, {"narration": "二つ目の文です。"}],
            }, ensure_ascii=False), encoding="utf-8")
            # API: both flags off -> no ASS generated (Dialogue 0), still valid mp4
            out = d / "noburn.mp4"
            res = enrich.enhance(str(inp), str(script), str(out),
                                 burn_captions=False, burn_overlays=False)
            self.assertFalse(res["burn_captions"])
            self.assertFalse(res["burn_overlays"])
            self.assertEqual(res["caption_dialogues"], 0)
            self.assertEqual(_probe_streams(out), {"video", "audio"})
            self.assertGreater(out.stat().st_size, 50_000)
            # default API: captions are burned (Dialogue > 0) -- old behavior preserved
            out_def = d / "default.mp4"
            res_def = enrich.enhance(str(inp), str(script), str(out_def))
            self.assertTrue(res_def["burn_captions"])
            self.assertTrue(res_def["burn_overlays"])
            self.assertGreater(res_def["caption_dialogues"], 0)
            # CLI: --no-burn-captions / --no-burn-overlays reach enhance()
            out_cli = d / "cli.mp4"
            buf = _io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["enhance", "--input", str(inp), "--script", str(script),
                               "--out", str(out_cli),
                               "--no-burn-captions", "--no-burn-overlays"])
            self.assertEqual(rc, 0)
            cli_res = json.loads(buf.getvalue())
            self.assertFalse(cli_res["burn_captions"])
            self.assertFalse(cli_res["burn_overlays"])
            self.assertEqual(cli_res["caption_dialogues"], 0)
            self.assertEqual(_probe_streams(out_cli), {"video", "audio"})

    def test_compose_and_enhance(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            bg, voice, bgm = d / "bg.mp4", d / "voice.wav", d / "bgm.wav"
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                            "testsrc2=size=540x960:rate=30:duration=6", "-c:v", "libx264",
                            "-pix_fmt", "yuv420p", str(bg)], check=True, capture_output=True)
            _voice(voice); _bgm(bgm)
            script = d / "script.json"
            script.write_text(json.dumps({
                "title": "テストのフック",
                "scenes": [{"narration": "一つ目のシーンです。これはテストです。"},
                           {"narration": "二つ目のシーンです。終わりです。"}],
            }, ensure_ascii=False), encoding="utf-8")
            out = d / "rich.mp4"
            res = enrich.compose(str(bg), str(voice), str(bgm), str(script), str(out),
                                 source_url="https://example.com/a", source_label="出典ラボ",
                                 width=540, height=960)
            self.assertEqual(res["mode"], "compose")
            self.assertTrue(out.exists() and out.stat().st_size > 100_000)
            self.assertEqual(_probe_streams(out), {"video", "audio"})
            sr = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0",
                                 "-show_entries", "stream=sample_rate,channels",
                                 "-of", "csv=p=0", str(out)], capture_output=True, text=True, check=True).stdout
            sr_i, ch_i = (int(x) for x in sr.strip().split(","))
            self.assertLessEqual(sr_i, 48000)  # playable everywhere (loudnorm would give 192k)
            self.assertEqual(ch_i, 2)
            dur = cap.probe_duration(str(out))
            self.assertTrue(5.8 <= dur <= 6.8, dur)
            # frame extraction (hook at 1s, CTA at 5.5s) must succeed and differ
            frames = []
            for t in ("1", "5.5"):
                fr = d / f"f{t}.png"
                subprocess.run(["ffmpeg", "-y", "-ss", t, "-i", str(out), "-frames:v", "1", str(fr)],
                               check=True, capture_output=True)
                self.assertGreater(fr.stat().st_size, 5_000)
                frames.append(fr.read_bytes())
            self.assertNotEqual(frames[0], frames[1])
            # audio is present throughout (mean volume well above silence) on the voice-free tail too
            vol = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(out),
                                  "-af", "volumedetect", "-f", "null", "-"],
                                 capture_output=True, text=True).stderr
            import re
            mean = float(re.search(r"mean_volume: (-?[\d.]+)", vol).group(1))
            self.assertGreater(mean, -45.0)

            out2 = d / "rich2.mp4"
            res2 = enrich.enhance(str(out), str(script), str(out2),
                                  source_url="https://example.com/a")
            self.assertEqual(res2["mode"], "enhance")
            self.assertEqual(_probe_streams(out2), {"video", "audio"})

            out3 = d / "rich3.webm"
            enrich.compose(str(bg), str(voice), str(bgm), str(script), str(out3),
                           source_url="https://example.com/a", width=540, height=960, fmt="webm")
            codecs = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name",
                 "-of", "csv=p=0", str(out3)], capture_output=True, text=True, check=True).stdout
            self.assertIn("vp9", codecs)
            self.assertIn("opus", codecs)

            # landscape (YouTube long-form): captions sized by height, 16:9 output
            p4 = str(d / "c4.ass")
            cap.make_ass(p4, [{"narration": "横型の長い文でも大きく表示されます。"}],
                         [(0.0, 4.0)], 1920, 1080, font_name="Zen Maru Gothic")
            style4 = [l for l in Path(p4).read_text(encoding="utf-8").splitlines()
                      if l.startswith("Style: Caption,")][0]
            self.assertEqual(int(style4.split(",")[2]), 120)  # min(1920//8, 1080//9)
            out4 = d / "rich_long.mp4"
            enrich.compose(str(bg), str(voice), str(bgm), str(script), str(out4),
                           source_url="https://example.com/a", width=960, height=540)
            size = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height", "-of", "csv=p=0", str(out4)],
                capture_output=True, text=True, check=True).stdout.strip()
            self.assertEqual(size, "960,540")


if __name__ == "__main__":
    unittest.main()
