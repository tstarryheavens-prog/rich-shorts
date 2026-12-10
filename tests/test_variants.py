import contextlib
import hashlib
import io as _io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from rich_shorts import enrich, variants as var

SCRIPT = {
    "title": "蓄電池で電気代ゼロへの挑戦",
    "scenes": [
        {"narration": "蓄電池を入れると夜の電気代が浮きます。"},
        {"narration": "停電の日も冷蔵庫は止まりませんでした。"},
    ],
}
LEDGER_KEYS = ["ts", "kind", "name", "metric", "value", "note"]


def _plain_video(p: Path, w: int = 360, h: int = 640, dur: float = 3.0) -> None:
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                    f"testsrc2=size={w}x{h}:rate=30:duration={dur}",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest", str(p)],
                   check=True, capture_output=True)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class TestBuildVariants(unittest.TestCase):
    def test_cross_product_four_variants(self):
        specs = var.build_variants(SCRIPT)
        self.assertEqual(len(specs), 4)
        self.assertEqual([s["variant_id"] for s in specs],
                         ["classic-A", "classic-B", "karaoke-A", "karaoke-B"])
        self.assertEqual({s["caption_style"] for s in specs}, {"classic", "karaoke"})
        self.assertEqual({s["hook_label"] for s in specs}, {"A", "B"})
        hooks = {s["hook_label"]: s["hook_text"] for s in specs}
        self.assertEqual(hooks["A"], SCRIPT["title"])  # A = title
        self.assertNotEqual(hooks["A"], hooks["B"])
        self.assertTrue(all(s["script_id"] == var.script_id(SCRIPT) for s in specs))
        self.assertEqual(len(var.script_id(SCRIPT)), 12)

    def test_explicit_and_script_hooks_and_validation(self):
        specs = var.build_variants(SCRIPT, hooks=["フック甲です", "フック乙です"])
        self.assertEqual({s["hook_text"] for s in specs}, {"フック甲です", "フック乙です"})
        script2 = {**SCRIPT, "ab_hooks": ["台本甲", "台本乙"]}
        specs2 = var.build_variants(script2)
        self.assertEqual({s["hook_text"] for s in specs2}, {"台本甲", "台本乙"})
        with self.assertRaises(ValueError):
            var.build_variants(SCRIPT, hooks=["only-one"])
        with self.assertRaises(ValueError):
            var.build_variants(SCRIPT, hooks=["same", "same"])
        with self.assertRaises(ValueError):
            var.build_variants(SCRIPT, styles=["classic", "bogus"])
        with self.assertRaises(ValueError):
            var.build_variants(SCRIPT, styles=["classic", "classic"])
        with self.assertRaises(ValueError):
            var.build_variants({"scenes": []})

    def test_derived_hooks_stay_distinct_when_title_equals_first_sentence(self):
        script = {"title": "同じ文です。", "scenes": [{"narration": "同じ文です。"}]}
        a, b = var.derive_hooks(script)
        self.assertNotEqual(a, b)


class TestLedger(unittest.TestCase):
    def test_site_revenue_tools_format_one_line_per_variant(self):
        specs = var.build_variants(SCRIPT, hooks=["フック甲", "フック乙"])
        with tempfile.TemporaryDirectory() as td:
            ledger = Path(td) / "sub" / "ab_ledger.jsonl"
            recs = var.write_variants_ledger(ledger, specs,
                                              outs=[f"v{i}.mp4" for i in range(4)])
            lines = ledger.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 4)  # 1 line per variant
            for line, rec, spec in zip(lines, recs, specs):
                got = json.loads(line)
                self.assertEqual(list(got.keys()), LEDGER_KEYS)  # site format, same order
                self.assertEqual(got["kind"], "shorts-ab")
                self.assertEqual(got["metric"], "generated")
                self.assertEqual(got["value"], 1.0)
                self.assertEqual(got["name"], f"{spec['script_id']}:{spec['variant_id']}")
                self.assertIn(f"style={spec['caption_style']}", got["note"])
                self.assertIn(f"hook={spec['hook_label']}", got["note"])
                self.assertIn(spec["hook_text"], got["note"])
                self.assertRegex(got["ts"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00$")
            # round-trip + aggregation mirrors site-revenue-tools summary
            loaded = var.load_ledger(ledger)
            self.assertEqual(len(loaded), 4)
            rows = var.summary(ledger)
            self.assertEqual(len(rows), 4)
            self.assertTrue(all(r["n"] == 1 and r["mean"] == 1.0 for r in rows))
            # append-only: a later performance metric uses the same name
            var.append_ledger(ledger, [var.ledger_record(
                specs[0], metric="views", value=1234.0)])
            self.assertEqual(len(ledger.read_text(encoding="utf-8").splitlines()), 5)
            views = [r for r in var.summary(ledger) if r["metric"] == "views"]
            self.assertEqual(len(views), 1)
            self.assertEqual(views[0]["name"], recs[0]["name"])
            self.assertEqual(views[0]["last"], 1234.0)
            self.assertEqual(var.load_ledger(Path(td) / "missing.jsonl"), [])


class TestVariantAss(unittest.TestCase):
    def test_styles_produce_measurably_different_ass(self):
        specs = var.build_variants(SCRIPT)
        by_style = {}
        with tempfile.TemporaryDirectory() as td:
            for spec in specs[:2] + specs[2:3]:
                p = str(Path(td) / f"{spec['variant_id']}.ass")
                var.make_variant_ass(spec, SCRIPT["scenes"],
                                     [(0.0, 3.0), (3.0, 6.0)], p)
                by_style[spec["caption_style"]] = Path(p).read_text(encoding="utf-8")
        classic, karaoke = by_style["classic"], by_style["karaoke"]
        self.assertIn("Dialogue:", classic)
        self.assertNotIn("\\kf", classic)
        self.assertIn("\\kf", karaoke)
        self.assertIn("蓄電池を", karaoke)  # same narration in both styles (\\kf tags split units)
        self.assertIn("浮きます。", karaoke)
        self.assertNotEqual(classic, karaoke)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg required")
class TestEnhanceVariantsRender(unittest.TestCase):
    def test_api_renders_four_variants_and_ledger(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            inp, script = d / "in.mp4", d / "script.json"
            _plain_video(inp)
            script.write_text(json.dumps(SCRIPT, ensure_ascii=False), encoding="utf-8")
            res = var.enhance_variants(str(inp), str(script), str(d / "ab"),
                                       hooks=["フック甲の文言", "フック乙の文言"])
            self.assertEqual(res["variant_count"], 4)
            self.assertEqual(res["ledger_lines"], 4)
            outs = [Path(v["out"]) for v in res["variants"]]
            self.assertTrue(all(p.exists() and p.stat().st_size > 10_000 for p in outs))
            # every pair differs: style (ASS) and hook text are both burned in
            self.assertEqual(len({_sha(p) for p in outs}), 4)
            for v in res["variants"]:
                self.assertEqual(v["result"]["caption_style"], v["caption_style"])
                self.assertEqual(v["result"]["hook_text"], v["hook_text"])
                self.assertGreater(v["result"]["caption_dialogues"], 0)
            lines = Path(res["ledger"]).read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 4)
            for line in lines:
                self.assertEqual(list(json.loads(line).keys()), LEDGER_KEYS)
            # invalid caption style is rejected by the single-render path too
            with self.assertRaises(ValueError):
                enrich.enhance(str(inp), str(script), str(d / "x.mp4"),
                               caption_style="bogus")

    def test_cli_ab_variants_and_single_overrides(self):
        from rich_shorts import cli
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            inp, script = d / "in.mp4", d / "script.json"
            _plain_video(inp, dur=2.0)
            script.write_text(json.dumps(SCRIPT, ensure_ascii=False), encoding="utf-8")
            buf = _io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["ab-variants", "--input", str(inp),
                               "--script", str(script), "--out-dir", str(d / "ab"),
                               "--hook", "CLIフック甲", "--hook", "CLIフック乙"])
            self.assertEqual(rc, 0)
            got = json.loads(buf.getvalue())
            self.assertEqual(got["variant_count"], 4)
            self.assertEqual(got["ledger_lines"], 4)
            self.assertTrue(Path(got["ledger"]).exists())
            self.assertEqual(len({v["variant_id"] for v in got["variants"]}), 4)
            # single-render overrides on enhance
            buf = _io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["enhance", "--input", str(inp), "--script", str(script),
                               "--out", str(d / "one.mp4"), "--hook-text", "単体フック",
                               "--caption-style", "karaoke"])
            self.assertEqual(rc, 0)
            one = json.loads(buf.getvalue())
            self.assertEqual(one["hook_text"], "単体フック")
            self.assertEqual(one["caption_style"], "karaoke")
            self.assertTrue(one["karaoke"])


if __name__ == "__main__":
    unittest.main()
