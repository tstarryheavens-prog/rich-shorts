import contextlib
import io as _io
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from rich_shorts import captions as cap
from rich_shorts import enrich
from rich_shorts import publish as pub


def _two_tone_video(p: Path, w: int = 360, h: int = 640, dur_each: float = 2.0) -> None:
    """First half a solid black frame, second half animated testsrc2:
    the sharpness scorer must prefer the second half."""
    graph = ("[0:v][1:v]concat=n=2:v=1:a=0,format=yuv420p[v]")
    Path(str(p) + ".graph").write_text(graph, encoding="utf-8")
    subprocess.run(
        ["ffmpeg", "-y",
         "-f", "lavfi", "-i", f"color=black:size={w}x{h}:rate=30:duration={dur_each}",
         "-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate=30:duration={dur_each}",
         "-filter_complex_script", str(p) + ".graph", "-map", "[v]",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(p)],
        check=True, capture_output=True)


def _plain_video(p: Path, w: int = 360, h: int = 640, dur: float = 4.0) -> None:
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                    f"testsrc2=size={w}x{h}:rate=30:duration={dur}",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest", str(p)],
                   check=True, capture_output=True)


class TestSrt(unittest.TestCase):
    def test_srt_cues_and_timestamps(self):
        scenes = [{"narration": "一つ目です。二つ目です！"}, {"narration": "短い三つ目"}]
        text = cap.srt_text(scenes, [(0.0, 4.0), (4.0, 6.0)])
        cues = re.findall(r"^(\d+)\n(\d{2}:\d{2}:\d{2},\d{3}) --> (\d{2}:\d{2}:\d{2},\d{3})\n(.+)$",
                          text, re.M)
        self.assertEqual([c[0] for c in cues], ["1", "2", "3"])
        self.assertEqual(cues[0][1], "00:00:00,000")
        self.assertEqual(cues[0][2], "00:00:02,000")  # equal-width split of scene 1
        self.assertEqual(cues[2][3], "短い三つ目")
        self.assertEqual(cues[-1][2], "00:00:06,000")  # last cue ends at span end
        self.assertNotIn("\\", text)  # plain text: no ASS tags
        # write/read round-trip + empty scenes produce an empty file
        with tempfile.TemporaryDirectory() as td:
            p = str(Path(td) / "x.srt")
            cap.make_srt(p, scenes, [(0.0, 4.0), (4.0, 6.0)])
            self.assertEqual(Path(p).read_text(encoding="utf-8"), text)
            cap.make_srt(p, [{"narration": ""}], [(0.0, 1.0)])
            self.assertEqual(Path(p).read_text(encoding="utf-8"), "")


class TestUtmAndDescription(unittest.TestCase):
    def test_add_utm(self):
        u = pub.add_utm("https://example.com/a?x=1&utm_source=old#frag", campaign="v7")
        parts = urlsplit(u)
        q = parse_qs(parts.query)
        self.assertEqual(q["x"], ["1"])                       # other params preserved
        self.assertEqual(q["utm_source"], ["youtube"])        # old utm replaced, not duplicated
        self.assertEqual(q["utm_medium"], ["shorts"])
        self.assertEqual(q["utm_campaign"], ["v7"])
        self.assertNotIn("utm_content", q)                    # empty omitted
        self.assertEqual(parts.fragment, "frag")
        self.assertEqual(u.count("utm_source"), 1)
        self.assertEqual(pub.add_utm(""), "")
        self.assertEqual(pub.add_utm("  "), "")

    def test_normalize_hashtags(self):
        self.assertEqual(pub.normalize_hashtags("#蓄電池 蓄電池,Shorts"),
                         ["#蓄電池", "#Shorts"])
        self.assertEqual(pub.normalize_hashtags(["AIが", "#ai", ""]), ["#AIが", "#ai"])
        self.assertEqual(pub.normalize_hashtags(None), [])

    def test_make_description_template(self):
        text = pub.make_description("タイトルです", "本文の一文目です。",
                                    "https://example.com/a", hashtags=["蓄電池"])
        self.assertTrue(text.startswith("タイトルです\n\n本文の一文目です。\n\n出典: https://example.com/a?"))
        self.assertIn("utm_source=youtube&utm_medium=shorts", text)
        self.assertTrue(text.rstrip().endswith("#蓄電池 #Shorts"))
        # #Shorts is not doubled when the caller already supplied it
        text2 = pub.make_description(hashtags=["shorts", "蓄電池"])
        self.assertEqual(text2.strip(), "#shorts #蓄電池")
        # no URL -> no 出典 line, no UTM params anywhere
        self.assertNotIn("utm_", text2)

    def test_description_from_script(self):
        with tempfile.TemporaryDirectory() as td:
            script = Path(td) / "s.json"
            script.write_text(json.dumps({
                "title": "台本タイトル",
                "hashtags": ["蓄電池", "DR"],
                "scenes": [{"narration": "一文目です。"}, {"narration": "二文目です。"}],
            }, ensure_ascii=False), encoding="utf-8")
            text, info = pub.description_from_script(
                str(script), url="https://example.com/x", source_label="出典ラボ",
                utm_campaign="v7")
            self.assertIn("台本タイトル", text)
            self.assertIn("一文目です。\n二文目です。", text)
            self.assertIn("出典ラボ: https://example.com/x?", text)
            self.assertIn("utm_campaign=v7", info["url"])
            self.assertEqual(info["hashtags"], ["#蓄電池", "#DR"])
            # explicit hashtags argument wins over the script values
            _t, info2 = pub.description_from_script(str(script), hashtags="独自タグ")
            self.assertEqual(info2["hashtags"], ["#独自タグ"])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg required")
class TestThumbnailAndIntegration(unittest.TestCase):
    def test_candidate_times_avoid_tail(self):
        # last scene midpoint (5.0) sits in the CTA tail and must be dropped
        self.assertEqual(pub.candidate_times(6.0, [(0, 2), (2, 4), (4, 6)], avoid_tail_sec=2.5),
                         [1.0, 3.0])
        self.assertTrue(pub.candidate_times(6.0))  # even spread without spans

    def test_best_frame_prefers_sharp_half_and_burns_title(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            vid = d / "v.mp4"
            _two_tone_video(vid)
            pick = pub.pick_best_frame(str(vid), spans=[(0.0, 2.0), (2.0, 4.0)])
            self.assertGreaterEqual(pick["time"], 2.0, pick)  # testsrc2 half, not black
            scores = {c["time"]: c["score"] for c in pick["candidates"]}
            self.assertGreater(scores[pick["time"]], scores[1.0])  # black frame scores low

            thumb = d / "t.jpg"
            res = pub.make_thumbnail(str(vid), str(thumb), title="焼き付けタイトルです",
                                     at=pick["time"])
            self.assertEqual((res["width"], res["height"]), (360, 640))
            self.assertGreater(thumb.stat().st_size, 5_000)
            size = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height", "-of", "csv=p=0", str(thumb)],
                capture_output=True, text=True, check=True).stdout.strip()
            self.assertEqual(size, "360,640")
            # title band: no-title render differs inside the top band
            plain = d / "p.jpg"
            pub.make_thumbnail(str(vid), str(plain), title="", at=pick["time"])
            self.assertNotEqual(thumb.read_bytes(), plain.read_bytes())
            def band_mean(pth: Path) -> float:
                out = subprocess.run(
                    ["ffmpeg", "-v", "error", "-i", str(pth),
                     "-vf", "crop=360:120:0:0,format=gray", "-f", "rawvideo", "-"],
                    capture_output=True, check=True).stdout
                return sum(out) / len(out)
            self.assertNotEqual(band_mean(thumb), band_mean(plain))

    def test_enhance_and_cli_publish_artifacts(self):
        from rich_shorts import cli
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            inp = d / "in.mp4"
            _plain_video(inp)
            script = d / "script.json"
            script.write_text(json.dumps({
                "title": "公開物のテスト",
                "hashtags": ["蓄電池"],
                "scenes": [{"narration": "一つ目の文です。"}, {"narration": "二つ目の文です。"}],
            }, ensure_ascii=False), encoding="utf-8")
            # API: default off -> no artifacts, keys present with empty values
            out0 = d / "off.mp4"
            res0 = enrich.enhance(str(inp), str(script), str(out0))
            self.assertIsNone(res0["srt"]); self.assertIsNone(res0["thumbnail"])
            self.assertIsNone(res0["description"])
            self.assertFalse((d / "off.srt").exists())

            # API: all on
            out = d / "rich.mp4"
            res = enrich.enhance(str(inp), str(script), str(out),
                                 source_url="https://example.com/a",
                                 srt=True, thumbnail=True, description=True,
                                 utm_campaign="v7")
            srt_p, thumb_p, desc_p = Path(res["srt"]), Path(res["thumbnail"]), Path(res["description"])
            self.assertTrue(srt_p.exists() and thumb_p.exists() and desc_p.exists(), res)
            self.assertEqual(srt_p.suffix, ".srt")
            self.assertEqual(res["srt_cues"], 2)
            self.assertEqual(len(re.findall(r" --> ", srt_p.read_text(encoding="utf-8"))), 2)
            # sidecar uses unclipped spans: the last cue runs to the full 4s duration
            self.assertIn("00:00:04,000", srt_p.read_text(encoding="utf-8"))
            self.assertGreater(thumb_p.stat().st_size, 5_000)
            self.assertLess(res["thumbnail_time"], 4.0 - 2.5 + 0.01)  # CTA tail avoided (4s, cta 2.5)
            desc = desc_p.read_text(encoding="utf-8")
            self.assertIn("utm_campaign=v7", desc)
            self.assertIn("#蓄電池", desc)
            self.assertEqual(res["hashtags"], ["#蓄電池"])

            # CLI flags + standalone subcommands
            out_cli = d / "cli.mp4"
            buf = _io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["enhance", "--input", str(inp), "--script", str(script),
                               "--out", str(out_cli), "--source-url", "https://example.com/b",
                               "--srt", "--thumbnail", "--description",
                               "--hashtag", "太陽光", "--utm-campaign", "cli"])
            self.assertEqual(rc, 0)
            cli_res = json.loads(buf.getvalue())
            self.assertTrue(Path(cli_res["srt"]).exists())
            self.assertTrue(Path(cli_res["thumbnail"]).exists())
            self.assertIn("#太陽光", Path(cli_res["description"]).read_text(encoding="utf-8"))

            for argv, key in (
                (["thumbnail", "--input", str(inp), "--out", str(d / "s.jpg"),
                  "--script", str(script)], "path"),
                (["srt", "--input", str(inp), "--script", str(script),
                  "--out", str(d / "s.srt")], "srt"),
                (["description", "--script", str(script), "--out", str(d / "s.txt"),
                  "--source-url", "https://example.com/c", "--utm-campaign", "sub"], "path"),
            ):
                buf = _io.StringIO()
                with contextlib.redirect_stdout(buf):
                    self.assertEqual(cli.main(argv), 0)
                got = json.loads(buf.getvalue())
                self.assertTrue(Path(got[key]).exists(), got)
            self.assertIn("utm_campaign=sub",
                          (d / "s.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
