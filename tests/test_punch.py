import contextlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from rich_shorts import enrich
from rich_shorts import cli


def _frame(path: Path, t: float) -> bytes:
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(path),
                        "-frames:v", "1", "-vf", "scale=135:240",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                       capture_output=True, check=True)
    assert len(r.stdout) == 135 * 240 * 3, len(r.stdout)
    return r.stdout


def _mae(a: bytes, b: bytes) -> float:
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def _bright(a: bytes) -> float:
    return sum(a) / len(a)


def _streams(p: Path) -> set[str]:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
                          "-of", "csv=p=0", str(p)], capture_output=True, text=True, check=True).stdout
    return set(out.split())


class TestTransitionChainPure(unittest.TestCase):
    def test_chain_on_off_and_components(self):
        on = enrich._transition_chain(540, 960, 30.0, [3.0], 0.12, 0.30)
        self.assertIn("zoompan=", on)
        self.assertIn("geq=", on)
        self.assertIn("1+0.1200*(", on)
        # crossfade only: no zoompan; punch only: no geq
        self.assertNotIn("zoompan=", enrich._transition_chain(540, 960, 30.0, [3.0], 0.0, 0.30))
        self.assertNotIn("geq=", enrich._transition_chain(540, 960, 30.0, [3.0], 0.12, 0.0))
        # nothing to do -> empty (callers keep the pre-existing chain)
        self.assertEqual(enrich._transition_chain(540, 960, 30.0, [], 0.12, 0.30), "")
        self.assertEqual(enrich._transition_chain(540, 960, 30.0, [3.0], 0.0, 0.0), "")

    def test_boundary_filtering(self):
        self.assertEqual(enrich.valid_transition_boundaries([0.1, 3.0, 3.2, 99.0], 6.0, 0.3), [3.0])
        self.assertEqual(enrich.valid_transition_boundaries([], 6.0, 0.3), [])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg required")
class TestPunchRender(unittest.TestCase):
    def _make_input(self, d: Path) -> tuple[Path, Path]:
        inp = d / "in.mp4"
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                        "testsrc2=size=540x960:rate=30:duration=6",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-shortest", str(inp)],
                       check=True, capture_output=True)
        script = d / "script.json"
        script.write_text(json.dumps({
            "title": "境界テスト",
            "scenes": [{"narration": "一つ目の文です。"}, {"narration": "二つ目の文です。"}],
        }, ensure_ascii=False), encoding="utf-8")
        return inp, script

    def test_enhance_punch_frame_diffs(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            inp, script = self._make_input(d)
            off, on = d / "off.mp4", d / "on.mp4"
            r_off = enrich.enhance(str(inp), str(script), str(off))
            self.assertFalse(r_off["punch_in"])
            self.assertEqual(r_off["transition_boundaries"], [])
            self.assertEqual(r_off["scene_boundaries"], [3.0])

            r_on = enrich.enhance(str(inp), str(script), str(on), punch_in=True)
            self.assertTrue(r_on["punch_in"])
            self.assertEqual(r_on["punch_zoom"], 0.12)
            self.assertEqual(r_on["crossfade_sec"], 0.30)
            self.assertEqual(r_on["transition_boundaries"], [3.0])
            self.assertEqual(_streams(on), {"video", "audio"})
            b = r_on["transition_boundaries"][0]

            # far from the boundary the ON chain is (near-)identical to OFF
            self.assertLess(_mae(_frame(off, 0.5), _frame(on, 0.5)), 2.0)
            self.assertLess(_mae(_frame(off, b + 1.5), _frame(on, b + 1.5)), 2.0)
            # crossfade centre: picture dips to black (captions/progress burned
            # afterwards still show, so not exactly 0)
            f_off, f_on = _frame(off, b), _frame(on, b)
            self.assertLess(_bright(f_on), 0.2 * _bright(f_off))
            self.assertGreater(_mae(f_off, f_on), 30.0)
            # punch-in after the dip: brightness back to normal, pixels moved (zoom)
            f_off2, f_on2 = _frame(off, b + 0.3), _frame(on, b + 0.3)
            self.assertGreater(_mae(f_off2, f_on2), 5.0)
            self.assertLess(abs(_bright(f_on2) - _bright(f_off2)), 0.25 * _bright(f_off2))

    def test_enhance_cli_and_script_flag(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            inp, script = self._make_input(d)
            out_cli = d / "cli.mp4"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["enhance", "--input", str(inp), "--script", str(script),
                               "--out", str(out_cli), "--punch-in"])
            self.assertEqual(rc, 0)
            res = json.loads(buf.getvalue())
            self.assertTrue(res["punch_in"])
            self.assertEqual(res["transition_boundaries"], [3.0])
            self.assertEqual(_streams(out_cli), {"video", "audio"})

            # script-embedded "punch_in": true also enables it
            script2 = d / "script2.json"
            data = json.loads(script.read_text(encoding="utf-8"))
            data["punch_in"] = True
            script2.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            out2 = d / "script.mp4"
            res2 = enrich.enhance(str(inp), str(script2), str(out2))
            self.assertTrue(res2["punch_in"])
            self.assertEqual(_streams(out2), {"video", "audio"})

    def test_compose_punch(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            inp, script = self._make_input(d)  # reuse script only
            # tiny voice/bgm wavs via lavfi encodes to wav files
            voice = d / "voice.wav"
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                            "sine=frequency=220:duration=6", str(voice)],
                           check=True, capture_output=True)
            bgm = d / "bgm.wav"
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                            "sine=frequency=110:duration=6", str(bgm)],
                           check=True, capture_output=True)
            out = d / "compose_punch.mp4"
            res = enrich.compose(str(inp), str(voice), str(bgm), str(script), str(out),
                                 width=540, height=960, punch_in=True)
            self.assertTrue(res["punch_in"])
            self.assertTrue(res["transition_boundaries"])
            self.assertEqual(_streams(out), {"video", "audio"})
            b = res["transition_boundaries"][0]
            self.assertLess(_bright(_frame(out, b)), 60.0)


if __name__ == "__main__":
    unittest.main()
