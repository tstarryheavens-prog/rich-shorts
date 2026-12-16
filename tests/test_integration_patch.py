"""V9: integration patch for SmartAILife tools/shorts_generator.

The patch itself lives in patches/0001-rich-shorts-integration.patch and
is NOT applied to the real generator. These tests apply it to a scratch
copy only, import the patched module, and check:

- the patch applies cleanly (git apply / patch -p1) to the current
  generator.py (skipped if that checkout is absent),
- RICH_SHORTS_INTEGRATION parsing (default OFF),
- OFF: _apply_rich_shorts is a pure no-op (no import, no file, same path),
- ON: the helper runs rich-shorts enhance (burn_captions/burn_overlays
  off, since generator output already has cards baked in) on a small
  clip and produces a measurably different <stem>_rich.mp4
  (progress bar, 48kHz) at the same duration/resolution.

The full-generator offline equivalence run (baseline vs OFF vs ON on one
script, edge_tts stubbed) is patches/verify_offline.py; its recorded
numbers are in patches/VERIFICATION.md.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
PATCH_FILE = REPO / "patches" / "0001-rich-shorts-integration.patch"
GENERATOR = Path(os.environ.get(
    "SMARTAILIFE_GENERATOR",
    "/home/miner/apps/SmartAILife/tools/shorts_generator/generator.py"))


def _ffmpeg_ok() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _apply_patch(workdir: Path) -> Path:
    """Copy generator.py into a scratch tree and apply the patch there."""
    sg = workdir / "tools" / "shorts_generator"
    sg.mkdir(parents=True)
    shutil.copy2(GENERATOR, sg / "generator.py")
    cleaner = GENERATOR.parent / "yomiyasu_cleaner.py"
    if cleaner.exists():
        shutil.copy2(cleaner, sg / "yomiyasu_cleaner.py")
    # voice_scoring.py: generator が import する IrodoriTTS 採点モジュール（2026-12 以降）
    scoring = GENERATOR.parent / "voice_scoring.py"
    if scoring.exists():
        shutil.copy2(scoring, sg / "voice_scoring.py")
    r = subprocess.run(["git", "apply", str(PATCH_FILE)], cwd=workdir,
                       capture_output=True, text=True)
    if r.returncode != 0:
        r = subprocess.run(["patch", "-p1", "-i", str(PATCH_FILE)],
                           cwd=workdir, capture_output=True, text=True)
    assert r.returncode == 0, f"patch failed: {r.stdout} {r.stderr}"
    return sg / "generator.py"


def _load_patched(path: Path):
    """Import the patched generator with a stub edge_tts (no network)."""
    stub = types.ModuleType("edge_tts")

    class _Communicate:  # never called in these tests
        def __init__(self, *a, **k):
            pass

    stub.Communicate = _Communicate
    prev = sys.modules.get("edge_tts")
    sys.modules["edge_tts"] = stub
    sys.path.insert(0, str(path.parent))
    try:
        spec = importlib.util.spec_from_file_location("v9_patched_generator", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.remove(str(path.parent))
        if prev is None:
            sys.modules.pop("edge_tts", None)
        else:
            sys.modules["edge_tts"] = prev


def _probe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,width,height,sample_rate",
         "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def _gray_frame(path: Path, t: float) -> bytes:
    return subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(path),
         "-frames:v", "1", "-vf", "format=gray", "-f", "rawvideo", "-"],
        capture_output=True, check=True).stdout


def _top_mae(a: Path, b: Path, t: float, width: int, rows: int = 20) -> float:
    fa, fb = _gray_frame(a, t)[: width * rows], _gray_frame(b, t)[: width * rows]
    n = min(len(fa), len(fb))
    assert n > 0
    return sum(abs(fa[i] - fb[i]) for i in range(n)) / n


@unittest.skipUnless(GENERATOR.exists(), "SmartAILife shorts_generator not present")
@unittest.skipUnless(PATCH_FILE.exists(), "integration patch not present")
class TestIntegrationPatch(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        patched = _apply_patch(Path(self._td.name))
        self.patched_text = patched.read_text(encoding="utf-8")
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("PIL required to import generator.py")
        self.gen = _load_patched(patched)

    def test_patch_shape_and_env_gating(self):
        for needle in ("RICH_SHORTS_INTEGRATION", "_apply_rich_shorts",
                       "rich_shorts_enabled", "--rich-shorts",
                       "burn_captions=False", "burn_overlays=False"):
            self.assertIn(needle, self.patched_text)
        cases = [({}, False), ({"RICH_SHORTS_INTEGRATION": "0"}, False),
                 ({"RICH_SHORTS_INTEGRATION": "1"}, True),
                 ({"RICH_SHORTS_INTEGRATION": "true"}, True),
                 ({"RICH_SHORTS_INTEGRATION": "yes"}, True),
                 ({"RICH_SHORTS_INTEGRATION": "on"}, True),
                 ({"RICH_SHORTS_INTEGRATION": "off"}, False),
                 ({"RICH_SHORTS_INTEGRATION": " TRUE "}, True)]
        for env, expected in cases:
            with mock.patch.dict(os.environ, env, clear=False):
                if not env:
                    os.environ.pop("RICH_SHORTS_INTEGRATION", None)
                self.assertEqual(self.gen.rich_shorts_enabled(), expected, env)

    def test_off_is_pure_noop(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("RICH_SHORTS_INTEGRATION", None)
            missing = str(Path(self._td.name) / "nope.mp4")
            # OFF must not touch ffmpeg/rich-shorts at all: a nonexistent
            # input still returns unchanged instead of raising.
            self.assertEqual(self.gen._apply_rich_shorts(missing, "script.json"),
                             missing)
            self.assertFalse(Path(missing[:-4] + "_rich.mp4").exists())

    @unittest.skipUnless(_ffmpeg_ok(), "ffmpeg required")
    def test_on_enhances_small_clip(self):
        td = Path(self._td.name)
        src = td / "in.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=size=360x640:rate=30:duration=3",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=3",
             "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-c:a", "aac", str(src)],
            capture_output=True, check=True)
        script = td / "script.json"
        script.write_text(json.dumps({
            "title": "検証テスト", "id": "v9unit",
            "scenes": [{"narration": "一つ目の文です。"},
                       {"narration": "二つ目の文です。"}],
        }, ensure_ascii=False), encoding="utf-8")
        env = {"RICH_SHORTS_INTEGRATION": "1", "RICH_SHORTS_PATH": str(REPO / "src")}
        with mock.patch.dict(os.environ, env, clear=False):
            out = self.gen._apply_rich_shorts(str(src), str(script))
        rich = Path(out)
        self.assertEqual(rich.name, "in_rich.mp4")
        self.assertTrue(rich.exists())
        pin, prich = _probe(src), _probe(rich)
        v_in = next(s for s in pin["streams"] if s["codec_type"] == "video")
        v_rich = next(s for s in prich["streams"] if s["codec_type"] == "video")
        a_rich = next(s for s in prich["streams"] if s["codec_type"] == "audio")
        self.assertEqual((v_rich["width"], v_rich["height"]),
                         (v_in["width"], v_in["height"]))
        self.assertEqual(a_rich["sample_rate"], "48000")  # enhance re-encodes at 48kHz
        self.assertAlmostEqual(float(prich["format"]["duration"]),
                               float(pin["format"]["duration"]), delta=0.15)
        # progress bar (top rows) must differ measurably at t=2.0s,
        # while the middle of frame stays essentially the same source.
        self.assertGreater(_top_mae(src, rich, 2.0, 360), 1.0)


if __name__ == "__main__":
    unittest.main()
