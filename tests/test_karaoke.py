import contextlib
import io
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from rich_shorts import captions as cap
from rich_shorts import enrich


def _dialogues(ass_text: str) -> list[str]:
    return [l for l in ass_text.splitlines() if l.startswith("Dialogue:")]


def _kf_values(ass_text: str) -> list[int]:
    return [int(x) for x in re.findall(r"\\kf(\d+)", ass_text)]


def _strip_tags(dialogue: str) -> str:
    text = dialogue.split(",,", 9)[-1] if ",," in dialogue else dialogue
    # Dialogue fields: everything after the 9th comma is the Text field
    parts = dialogue.split(",", 9)
    text = parts[9] if len(parts) > 9 else dialogue
    text = re.sub(r"\{[^}]*\}", "", text)
    return text.replace("\\N", "").replace("\\{", "{").replace("\\}", "}")


class TestKaraokePure(unittest.TestCase):
    def test_normalize_shapes(self):
        got = cap.normalize_word_timings([
            {"word": "world", "start_time": 1.0, "end_time": 1.5},
            {"text": "hello", "offset": 0.5, "duration": 0.4},
            ["again", 2.0, 2.25],
            {"bad": True},
            {"word": "  ", "start": 3, "end": 4},
        ])
        self.assertEqual([t.text for t in got], ["hello", "world", "again"])  # sorted
        self.assertAlmostEqual(got[0].end, 0.9)
        self.assertAlmostEqual(got[2].end, 2.25)
        # nested segment shape (faster-whisper / Irodori style)
        nested = cap.normalize_word_timings({"segments": [
            {"text": "ignored segment text", "start": 0.0, "end": 2.0,
             "words": [{"word": "a", "start": 0.0, "end": 0.5},
                       {"word": "b", "start": 0.5, "end": 1.0}]},
            {"text": "whole segment", "start": 2.0, "end": 3.0},
        ]})
        self.assertEqual([t.text for t in nested], ["a", "b", "whole segment"])
        # zero-length stamps are clamped, not dropped
        clamped = cap.normalize_word_timings([{"word": "x", "start": 1.0, "end": 1.0}])
        self.assertGreater(clamped[0].end, clamped[0].start)

    def test_estimate_spans_cover_interval_proportionally(self):
        spans = cap.estimate_word_spans("短い。とても長い文節です。", 1.0, 5.0)
        self.assertEqual(spans[0].start, 1.0)
        self.assertEqual(spans[-1].end, 5.0)
        self.assertEqual("".join(s.text for s in spans), "短い。とても長い文節です。")
        for a, b in zip(spans, spans[1:]):
            self.assertAlmostEqual(a.end, b.start)
        # wider units get longer spans than narrow ones
        durs = [s.end - s.start for s in spans]
        self.assertAlmostEqual(sum(durs), 4.0)
        self.assertGreater(max(durs), min(durs))
        self.assertEqual(cap.estimate_word_spans("", 0, 1), [])

    def test_word_spans_align_different_tokenization(self):
        # TTS words differ from tokenize_units phrases; concat text still matches
        timings = [cap.WordTiming("AI", 0.0, 1.0), cap.WordTiming("が蓄電池", 1.0, 2.0),
                   cap.WordTiming("を最適化", 2.0, 3.0), cap.WordTiming("します。", 3.0, 4.0)]
        spans = cap.word_spans_for_text("AIが蓄電池を最適化します。", 0.0, 4.0, timings)
        self.assertEqual("".join(s.text for s in spans), "AIが蓄電池を最適化します。")
        self.assertAlmostEqual(spans[0].start, 0.0)
        self.assertAlmostEqual(spans[-1].end, 4.0)
        for a, b in zip(spans, spans[1:]):
            self.assertAlmostEqual(a.end, b.start)
        # mismatched text (kana reading vs script): bounded estimate, no crash
        bad = [cap.WordTiming("エーアイが", 0.5, 1.5)]
        spans2 = cap.word_spans_for_text("AIが蓄電池です。", 0.0, 4.0, bad)
        self.assertEqual("".join(s.text for s in spans2), "AIが蓄電池です。")
        self.assertAlmostEqual(spans2[0].start, 0.5)  # clamped to timing bounds
        # no overlap -> plain estimate over the interval
        spans3 = cap.word_spans_for_text("AIが蓄電池です。", 0.0, 4.0,
                                         [cap.WordTiming("x", 10.0, 11.0)])
        self.assertAlmostEqual(spans3[0].start, 0.0)
        self.assertAlmostEqual(spans3[-1].end, 4.0)

    def test_make_ass_karaoke_estimated_and_timed(self):
        with tempfile.TemporaryDirectory() as td:
            scenes = [{"narration": "今日は良い天気です。"}]
            # default: unchanged behavior, no \kf anywhere
            p = str(Path(td) / "plain.ass")
            cap.make_ass(p, scenes, [(0.0, 5.0)], 540, 960)
            self.assertNotIn("\\kf", Path(p).read_text(encoding="utf-8"))
            # karaoke without timings: estimated; \kf sum == event duration (5.00s)
            p2 = str(Path(td) / "est.ass")
            cap.make_ass(p2, scenes, [(0.0, 5.0)], 540, 960, karaoke=True)
            txt2 = Path(p2).read_text(encoding="utf-8")
            ev = _dialogues(txt2)
            self.assertEqual(len(ev), 1)
            self.assertEqual(sum(_kf_values(txt2)), 500)
            self.assertEqual(_strip_tags(ev[0]), "今日は良い天気です。")
            # karaoke with explicit timings: first phrase really takes 1.0s
            p3 = str(Path(td) / "timed.ass")
            timings = [{"word": "今日は", "start": 0.2, "end": 1.2},
                       {"word": "良い天気", "start": 1.2, "end": 3.0},
                       {"word": "です。", "start": 3.0, "end": 4.0}]
            cap.make_ass(p3, scenes, [(0.0, 5.0)], 540, 960, word_timings=timings)
            txt3 = Path(p3).read_text(encoding="utf-8")
            ev3 = _dialogues(txt3)[0]
            self.assertEqual(_kf_values(txt3)[0], 100)  # 0.2s..1.2s
            self.assertEqual(sum(_kf_values(txt3)), 380)  # 0.2s..4.0s
            self.assertIn(",0:00:00.20,0:00:04.00,", ev3)  # event follows TTS times
            self.assertEqual(_strip_tags(ev3), "今日は良い天気です。")
            # timings via JSON file path also work
            tj = Path(td) / "timings.json"
            tj.write_text(json.dumps(timings, ensure_ascii=False), encoding="utf-8")
            p4 = str(Path(td) / "file.ass")
            cap.make_ass(p4, scenes, [(0.0, 5.0)], 540, 960, word_timings=str(tj))
            self.assertIn("\\kf100", Path(p4).read_text(encoding="utf-8"))
            # long sentence wraps to multiple lines; \kf still sums to duration
            p5 = str(Path(td) / "long.ass")
            cap.make_ass(p5, [{"narration": "あ" * 60 + "です。とても長い文です。"}],
                         [(0.0, 8.0)], 540, 960, karaoke=True)
            txt5 = Path(p5).read_text(encoding="utf-8")
            # two sentences = two events (existing one-sentence-one-block rule);
            # estimated \kf durations across both events sum to the 8s span
            self.assertEqual(len(_dialogues(txt5)), 2)
            self.assertEqual(sum(_kf_values(txt5)), 800)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg required")
class TestKaraokeRender(unittest.TestCase):
    def test_enhance_and_cli_karaoke(self):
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
            timings = [{"word": "一つ目", "start": 0.2, "end": 1.2},
                       {"word": "の文", "start": 1.2, "end": 2.0},
                       {"word": "です。", "start": 2.0, "end": 2.8},
                       {"word": "二つ目", "start": 3.2, "end": 4.2},
                       {"word": "の文です。", "start": 4.2, "end": 5.2}]
            tj = d / "timings.json"
            tj.write_text(json.dumps(timings, ensure_ascii=False), encoding="utf-8")

            def streams(p: Path) -> set[str]:
                out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                                      "stream=codec_type", "-of", "csv=p=0", str(p)],
                                     capture_output=True, text=True, check=True).stdout
                return set(out.split())

            # API with timings embedded in the script JSON
            script = d / "script.json"
            script.write_text(json.dumps({
                "title": "カラオケテスト",
                "scenes": [{"narration": "一つ目の文です。"}, {"narration": "二つ目の文です。"}],
                "word_timings": timings,
            }, ensure_ascii=False), encoding="utf-8")
            out = d / "api.mp4"
            res = enrich.enhance(str(inp), str(script), str(out))
            self.assertTrue(res["karaoke"])
            self.assertEqual(res["word_timing_count"], len(timings))
            self.assertEqual(streams(out), {"video", "audio"})

            # API estimated mode (--karaoke without timings)
            out2 = d / "api_est.mp4"
            script2 = d / "script2.json"
            script2.write_text(json.dumps({
                "title": "カラオケテスト",
                "scenes": [{"narration": "一つ目の文です。"}, {"narration": "二つ目の文です。"}],
            }, ensure_ascii=False), encoding="utf-8")
            res2 = enrich.enhance(str(inp), str(script2), str(out2), karaoke=True)
            self.assertTrue(res2["karaoke"])
            self.assertEqual(res2["word_timing_count"], 0)  # estimated
            self.assertEqual(streams(out2), {"video", "audio"})

            # CLI: --karaoke --word-timings reaches enhance()
            out3 = d / "cli.mp4"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["enhance", "--input", str(inp), "--script", str(script2),
                               "--out", str(out3), "--karaoke",
                               "--word-timings", str(tj)])
            self.assertEqual(rc, 0)
            cli_res = json.loads(buf.getvalue())
            self.assertTrue(cli_res["karaoke"])
            self.assertEqual(cli_res["word_timing_count"], len(timings))
            self.assertEqual(streams(out3), {"video", "audio"})

            # default (no karaoke anywhere): karaoke off, still valid
            out4 = d / "plain.mp4"
            res4 = enrich.enhance(str(inp), str(script2), str(out4))
            self.assertFalse(res4["karaoke"])
            self.assertEqual(streams(out4), {"video", "audio"})

            # compose API: karaoke + timings path
            voice = d / "voice.wav"
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                            "sine=frequency=330:duration=6", str(voice)],
                           check=True, capture_output=True)
            out5 = d / "compose.mp4"
            res5 = enrich.compose(str(inp), str(voice), str(voice), str(script2),
                                  str(out5), width=540, height=960,
                                  karaoke=True, word_timings=str(tj))
            self.assertTrue(res5["karaoke"])
            self.assertEqual(res5["word_timing_count"], len(timings))
            self.assertEqual(streams(out5), {"video", "audio"})


if __name__ == "__main__":
    unittest.main()
