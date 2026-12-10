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
from rich_shorts import cli
from rich_shorts import enrich


def _frame(path: Path, t: float) -> bytes:
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(path),
                        "-frames:v", "1", "-vf", "scale=135:240",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                       capture_output=True, check=True)
    assert len(r.stdout) == 135 * 240 * 3, len(r.stdout)
    return r.stdout


def _mae(a: bytes, b: bytes) -> float:
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def _streams(p: Path) -> set[str]:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
                          "-of", "csv=p=0", str(p)], capture_output=True, text=True, check=True).stdout
    return set(out.split())


def _ass(path: Path, scenes, spans, w=540, h=960, **kw) -> str:
    cap.make_ass(str(path), scenes, spans, w, h, **kw)
    return path.read_text(encoding="utf-8")


def _style_margins(text: str):
    style = [l for l in text.splitlines() if l.startswith("Style: Caption,")][0]
    parts = style.split(",")
    return int(parts[19]), int(parts[20]), int(parts[21])  # MarginL, MarginR, MarginV


def _move(text: str):
    m = re.search(r"\\move\((\d+),(\d+),(\d+),(\d+)\)", text)
    return tuple(int(x) for x in m.groups()) if m else None


class TestSafeZonePresets(unittest.TestCase):
    def test_preset_values_and_ordering(self):
        self.assertEqual(cap.list_safe_zones(), ["reels", "shorts", "tiktok"])
        s = cap.SAFE_ZONES["shorts"]; t = cap.SAFE_ZONES["tiktok"]; r = cap.SAFE_ZONES["reels"]
        # bottom UI block deepest on TikTok, then Shorts, then Reels
        self.assertGreater(t.bottom, s.bottom)
        self.assertGreater(s.bottom, r.bottom)
        # top header tallest on Reels, then TikTok, then Shorts
        self.assertGreater(r.top, t.top)
        self.assertGreater(t.top, s.top)
        # right action rail widest on TikTok, then Shorts, then Reels
        self.assertGreater(t.right, s.right)
        self.assertGreater(s.right, r.right)
        self.assertEqual({s.left, t.left, r.left}, {0.045})

    def test_resolve_aliases_none_and_unknown(self):
        self.assertIsNone(cap.resolve_safe_zone(None))
        self.assertIsNone(cap.resolve_safe_zone("none"))
        self.assertIsNone(cap.resolve_safe_zone(""))
        self.assertEqual(cap.resolve_safe_zone("YouTube-Shorts").name, "shorts")
        self.assertEqual(cap.resolve_safe_zone("TT").name, "tiktok")
        self.assertEqual(cap.resolve_safe_zone("ig-reels").name, "reels")
        self.assertIs(cap.resolve_safe_zone(cap.SAFE_ZONES["reels"]), cap.SAFE_ZONES["reels"])
        custom = cap.resolve_safe_zone({"top": 0.2, "bottom": 0.1, "left": 0.05, "right": 0.1})
        self.assertEqual((custom.name, custom.top), ("custom", 0.2))
        with self.assertRaises(ValueError):
            cap.resolve_safe_zone("bogus")
        with self.assertRaises(ValueError):
            cap.SafeZone("bad", top=0.6, bottom=0.0, left=0.0, right=0.0)

    def test_margins_pixels(self):
        # 1080x1920 reference frame
        self.assertEqual(cap.SAFE_ZONES["shorts"].margins(1080, 1920),
                         {"name": "shorts", "left": 49, "right": 162, "top": 192,
                          "bottom": 538, "safe_width": 869, "safe_height": 1190, "cx": 483})
        tt = cap.SAFE_ZONES["tiktok"].margins(540, 960)
        self.assertEqual((tt["left"], tt["right"], tt["top"], tt["bottom"], tt["safe_width"], tt["cx"]),
                         (24, 97, 144, 307, 419, 233))
        # presets are portrait-only
        self.assertIsNone(cap.effective_safe_zone("tiktok", 1920, 1080))
        self.assertIsNotNone(cap.effective_safe_zone("tiktok", 540, 960))


class TestSafeZoneAss(unittest.TestCase):
    SCENES = [{"narration": "これは「重要」です。80トークン超えの文です。"}]
    SPANS = [(0.0, 4.0)]

    def test_default_layout_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            default = _ass(d / "d.ass", self.SCENES, self.SPANS)
            none = _ass(d / "n.ass", self.SCENES, self.SPANS, safe_zone="none")
            land = _ass(d / "l.ass", self.SCENES, self.SPANS, w=960, h=540, safe_zone="tiktok")
            land_def = _ass(d / "ld.ass", self.SCENES, self.SPANS, w=960, h=540)
        self.assertEqual(default, none)
        self.assertEqual(land, land_def)  # landscape: preset ignored
        # pre-V10 anchor: side margins w//24, bottom h//5, centred move at (270, 768)
        self.assertEqual(_style_margins(default), (22, 22, 192))
        self.assertEqual(_move(default), (270, 768 + 48, 270, 768))

    def test_preset_layouts_in_ass(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            by_preset = {}
            for name in ("shorts", "tiktok", "reels"):
                by_preset[name] = _ass(d / f"{name}.ass", self.SCENES, self.SPANS, safe_zone=name)
            karaoke_tt = _ass(d / "ttk.ass", self.SCENES, self.SPANS,
                              safe_zone="tiktok", karaoke=True)
        # TikTok: MarginL/R = rail reservations, MarginV above the bottom UI block
        self.assertEqual(_style_margins(by_preset["tiktok"]), (24, 97, 307))
        self.assertEqual(_move(by_preset["tiktok"]), (233, 701, 233, 653))
        self.assertEqual(_style_margins(by_preset["shorts"]), (24, 81, 269))  # bottom .28*960=269
        self.assertEqual(_move(by_preset["shorts"]), (241, 739, 241, 691))  # cx=(24+459)//2
        # caption anchors rise monotonically with the preset bottom reservation
        ys = {k: _move(v)[3] for k, v in by_preset.items()}
        self.assertLess(ys["tiktok"], ys["shorts"])
        self.assertLess(ys["shorts"], ys["reels"])
        self.assertLess(ys["reels"], 768)  # all above the default anchor
        # karaoke path honours the same anchor/centre
        self.assertEqual(_move(karaoke_tt), _move(by_preset["tiktok"]))

    def test_preset_wraps_narrower(self):
        long_scenes = [{"narration": "あ" * 60}]
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            default = _ass(d / "d.ass", long_scenes, [(0.0, 6.0)])
            tt = _ass(d / "t.ass", long_scenes, [(0.0, 6.0)], safe_zone="tiktok")
        def _fs(text):
            ev = [l for l in text.splitlines() if l.startswith("Dialogue:")][0]
            return int(re.search(r"\\fscx100\\fscy100\)\\fs(\d+)", ev).group(1))
        # fitting to the safe width can only shrink (or keep) the event size
        self.assertLessEqual(_fs(tt), _fs(default))


class TestSafeZoneVideoChain(unittest.TestCase):
    ARGS = dict(width=540, height=960, dur=6.0, ass_name="captions.ass",
                hook_title="フック", cta_label="出典ラベル", cta_url="https://example.com/x")

    def setUp(self):
        enrich.FONT[0] = "/tmp/font.ttf"

    def test_default_chain_unchanged(self):
        chain = enrich._video_chain(**self.ARGS)
        self.assertIn(":x=(w-text_w)/2:y='h*0.16-56*max(0,1-t/0.5)'", chain)
        self.assertEqual(chain.count(":x=(w-text_w)/2"), 3)  # hook + CTA label + URL
        self.assertIn(":y=h*0.42", chain)
        self.assertIn(":y=h*0.52", chain)

    def test_preset_chain_hook_and_cta(self):
        tt = enrich._video_chain(**self.ARGS, safe_zone="tiktok")
        # hook drops below the TikTok top bar: 0.15 + 0.06; centred in safe width 419px
        self.assertIn(":x=24+(419-text_w)/2:y='h*0.210-56*max(0,1-t/0.5)'", tt)
        self.assertEqual(tt.count(":x=24+(419-text_w)/2"), 3)  # hook + CTA both safe-centred
        self.assertIn(":y=h*0.42", tt)  # CTA heights unchanged (inside the safe band)
        self.assertIn(":y=h*0.52", tt)
        self.assertNotIn("(w-text_w)/2", tt)

        shorts = enrich._video_chain(**self.ARGS, safe_zone="shorts")
        self.assertIn(":x=24+(435-text_w)/2:y='h*0.160-56*max(0,1-t/0.5)'", shorts)
        reels = enrich._video_chain(**self.ARGS, safe_zone="reels")
        self.assertIn(":x=24+(440-text_w)/2:y='h*0.230-56*max(0,1-t/0.5)'", reels)

        # long CTA text is fitted to the safe width, not 92% of the frame:
        # fontsize shrinks more under the preset than by default
        def _cta_fs(chain):
            m = re.search(r"cta_label\.txt:fontsize=(\d+)", chain)
            return int(m.group(1))
        long_args = {**self.ARGS, "cta_label": "あ" * 12}  # default fit 41px, preset fit 34px
        self.assertLess(_cta_fs(enrich._video_chain(**long_args, safe_zone="tiktok")),
                        _cta_fs(enrich._video_chain(**long_args)))

    def test_landscape_chain_ignores_preset(self):
        args = {**self.ARGS, "width": 960, "height": 540}
        self.assertEqual(enrich._video_chain(**args, safe_zone="tiktok"),
                         enrich._video_chain(**args))


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg required")
class TestSafeZoneRender(unittest.TestCase):
    def _make_input(self, d: Path, script_extra=None) -> tuple[Path, Path]:
        inp = d / "in.mp4"
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                        "testsrc2=size=540x960:rate=30:duration=6",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-shortest", str(inp)],
                       check=True, capture_output=True)
        script = d / "script.json"
        data = {"title": "セーフゾーンテストのタイトル",
                "scenes": [{"narration": "一つ目の文です。"}, {"narration": "二つ目の文です。"}]}
        if script_extra:
            data.update(script_extra)
        script.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return inp, script

    def test_enhance_default_vs_tiktok_and_cli(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            inp, script = self._make_input(d)
            out_def, out_tt = d / "def.mp4", d / "tt.mp4"
            r_def = enrich.enhance(str(inp), str(script), str(out_def),
                                   source_url="https://example.com/a")
            self.assertIsNone(r_def["safe_zone"])
            self.assertIsNone(r_def["safe_margins"])

            r_tt = enrich.enhance(str(inp), str(script), str(out_tt),
                                  source_url="https://example.com/a", safe_zone="tiktok")
            self.assertEqual(r_tt["safe_zone"], "tiktok")
            self.assertEqual((r_tt["safe_margins"]["left"], r_tt["safe_margins"]["right"],
                              r_tt["safe_margins"]["top"], r_tt["safe_margins"]["bottom"]),
                             (24, 97, 144, 307))
            self.assertEqual(_streams(out_tt), {"video", "audio"})
            # hook (t=1s) + captions visibly move: frames differ from default render
            self.assertGreater(_mae(_frame(out_def, 1.0), _frame(out_tt, 1.0)), 2.0)

            # CLI --safe-zone reaches enhance()
            out_cli = d / "cli.mp4"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["enhance", "--input", str(inp), "--script", str(script),
                               "--out", str(out_cli), "--safe-zone", "reels",
                               "--source-url", "https://example.com/a"])
            self.assertEqual(rc, 0)
            cli_res = json.loads(buf.getvalue())
            self.assertEqual(cli_res["safe_zone"], "reels")
            self.assertEqual(cli_res["safe_margins"]["bottom"], 259)  # .27*960
            self.assertEqual(_streams(out_cli), {"video", "audio"})

            # script-embedded platform also resolves; explicit "none" overrides it
            _, script2 = self._make_input(d, {"platform": "shorts"})
            out_s = d / "script.mp4"
            r_s = enrich.enhance(str(inp), str(script2), str(out_s))
            self.assertEqual(r_s["safe_zone"], "shorts")
            out_n = d / "none.mp4"
            r_n = enrich.enhance(str(inp), str(script2), str(out_n), safe_zone="none")
            self.assertIsNone(r_n["safe_zone"])

    def test_compose_safe_zone(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            inp, script = self._make_input(d)
            voice = d / "voice.wav"; bgm = d / "bgm.wav"
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                            "sine=frequency=220:duration=6", str(voice)],
                           check=True, capture_output=True)
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                            "sine=frequency=110:duration=6", str(bgm)],
                           check=True, capture_output=True)
            out = d / "compose_sz.mp4"
            res = enrich.compose(str(inp), str(voice), str(bgm), str(script), str(out),
                                 width=540, height=960, safe_zone="reels",
                                 source_url="https://example.com/a")
            self.assertEqual(res["safe_zone"], "reels")
            self.assertEqual(res["safe_margins"]["top"], 163)  # .17*960
            self.assertEqual(_streams(out), {"video", "audio"})


if __name__ == "__main__":
    unittest.main()
