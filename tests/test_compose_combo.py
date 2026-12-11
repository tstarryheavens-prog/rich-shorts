"""V11: compose with karaoke captions + Shorts safe zone simultaneously.

The voice input must be a narration-only WAV (single voice, no BGM bed)
and the BGM input a separate file. Reusing a finished-mix MP4's audio (or
the voice file itself) as both inputs doubles the BGM -- see README
"composeへの音声の渡し方".
"""
import subprocess
import tempfile
import unittest
from pathlib import Path

from rich_shorts import captions as cap
from rich_shorts import enrich


def _sine(path: Path, freq: int, dur: float = 6) -> None:
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                    f"sine=frequency={freq}:duration={dur}", str(path)],
                   check=True, capture_output=True)


def _script(path: Path) -> None:
    path.write_text(
        '{"title": "テスト #Shorts", "scenes": ['
        '{"card_title": "見出し1", "narration": "これは複合検証の字幕です。"},'
        '{"card_title": "見出し2", "narration": "カラオケと安全帯を同時に効かせます。"}]}',
        encoding="utf-8")


class TestComposeKaraokeSafeZone(unittest.TestCase):
    def test_ass_combo_kf_and_shorts_margins(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            script = d / "s.json"; _script(script)
            from rich_shorts.enrich import load_scenes
            _title, scenes = load_scenes(str(script))
            ass = d / "c.ass"
            zone = cap.resolve_safe_zone("shorts")
            cap.make_ass(str(ass), scenes, [(0.0, 3.0), (3.0, 6.0)], 540, 960,
                         karaoke=True, safe_zone=zone)
            text = ass.read_text(encoding="utf-8")
            self.assertIn(r"\kf", text)
            style = [ln for ln in text.splitlines() if ln.startswith("Style: Caption,")][0]
            parts = style.split(",")
            margin_v = int(parts[21])
            # shorts bottom = 28% of 960 -> 269 (round), applied as MarginV
            self.assertEqual(margin_v, 269)
            self.assertLess(int(parts[19]), int(parts[20]))  # MarginL < MarginR (right UI)

    def test_compose_combo(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            script = d / "s.json"; _script(script)
            voice = d / "voice.wav"; bgm = d / "bgm.wav"; bg = d / "bg.mp4"
            _sine(voice, 220)   # narration stand-in (single voice only)
            _sine(bgm, 110)     # separate BGM file -- never the voice file
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                            "color=c=blue:s=540x960:d=6:r=10", "-c:v", "libx264",
                            "-pix_fmt", "yuv420p", str(bg)],
                           check=True, capture_output=True)
            out = d / "combo.mp4"
            res = enrich.compose(str(bg), str(voice), str(bgm), str(script),
                                 str(out), width=540, height=960,
                                 karaoke=True, safe_zone="shorts",
                                 source_url="https://example.com/a")
            self.assertTrue(res["karaoke"])
            self.assertEqual(res["caption_style"], "karaoke")
            self.assertEqual(res["safe_zone"], "shorts")
            self.assertEqual(res["safe_margins"]["name"], "shorts")
            self.assertEqual(res["safe_margins"]["top"], 96)  # 10% of 960
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries",
                 "stream=codec_type,sample_rate", "-of", "csv=p=0", str(out)],
                capture_output=True, text=True, check=True).stdout
            self.assertIn("audio", probe)
            self.assertIn("48000", probe)


if __name__ == "__main__":
    unittest.main()
