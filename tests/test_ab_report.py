import contextlib
import io as _io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from rich_shorts import cli, variants as var


def _rec(ts, name, metric="generated", value=1.0, note=""):
    return {"ts": ts, "kind": "shorts-ab", "name": name,
            "metric": metric, "value": value, "note": note}


class TestAbReport(unittest.TestCase):
    def _ledger(self, d: Path) -> Path:
        p = d / "ab.jsonl"
        rows = [
            _rec("2026-12-11T00:00:00+00:00", "scriptAAA:classic-A",
                 note="style=classic hook=A hook_text=フック 甲 です out=/no/a.mp4 dialogues=2 duration=3.0 size=1000"),
            _rec("2026-12-11T01:00:00+00:00", "scriptAAA:classic-A",
                 note="style=classic hook=A hook_text=フック 甲 です out=/no/b.mp4 dialogues=4 duration=5.0 size=3000"),
            _rec("2026-12-11T02:00:00+00:00", "scriptAAA:karaoke-B",
                 note="style=karaoke hook=B hook_text=別フック out=/no/c.mp4 dialogues=3 duration=4.0 size=2000"),
            _rec("2026-12-11T03:00:00+00:00", "scriptAAA:classic-A",
                 metric="views", value=1234.0),
            # unrelated kind must be ignored
            {**_rec("2026-12-11T04:00:00+00:00", "scriptAAA:classic-A"), "kind": "other"},
        ]
        p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
                     + "\nnot-json{\n", encoding="utf-8")
        return p

    def test_parse_note_with_spaces_in_hook(self):
        n = var.parse_note("style=classic hook=A hook_text=フック 甲 です out=/x/y.mp4 dialogues=2 duration=3.5 size=42")
        self.assertEqual(n["style"], "classic")
        self.assertEqual(n["hook"], "A")
        self.assertEqual(n["hook_text"], "フック 甲 です")
        self.assertEqual(n["out"], "/x/y.mp4")
        self.assertEqual(n["dialogues"], 2)
        self.assertEqual(n["duration"], 3.5)
        self.assertEqual(n["size"], 42)
        self.assertIsNone(var.parse_note("")["size"])

    def test_report_groups_by_variant_and_script(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            rep = var.ab_report(self._ledger(d))
            self.assertEqual(rep["generated"], 3)
            self.assertEqual(rep["total_rows"], 5)  # broken JSON line skipped by load_ledger
            byv = {r["variant_id"]: r for r in rep["by_variant"]}
            self.assertEqual(set(byv), {"classic-A", "karaoke-B"})
            ca = byv["classic-A"]
            self.assertEqual(ca["generated"], 2)
            self.assertEqual(ca["duration"], {"n": 2, "mean": 4.0, "min": 3.0, "max": 5.0})
            self.assertEqual(ca["size"]["mean"], 2000.0)
            self.assertEqual(ca["dialogues"]["mean"], 3.0)
            self.assertEqual(ca["last_ts"], "2026-12-11T01:00:00+00:00")
            bs = {(r["script_id"], r["variant_id"]): r for r in rep["by_script_variant"]}
            self.assertEqual(bs[("scriptAAA", "classic-A")]["metrics"]["views"]["mean"], 1234.0)
            self.assertEqual(bs[("scriptAAA", "karaoke-B")]["generated"], 1)
            text = var.format_ab_report(rep)
            self.assertIn("| classic-A | 2 |", text)
            self.assertIn("4.00 (3.00-5.00, n=2)", text)
            self.assertIn("2000 (1000-3000, n=2)", text)

    def test_metrics_only_names_appear_with_generated_zero(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            led = d / "ab3.jsonl"
            rows = [
                _rec("2026-12-11T00:00:00+00:00", "seedAAA:uploaded",
                     metric="uploaded", value=1.0,
                     note="video_id=abc slug=s1"),
                _rec("2026-12-12T00:00:00+00:00", "seedAAA:uploaded",
                     metric="views", value=500.0,
                     note="video_id=abc slug=s1"),
            ]
            led.write_text("\n".join(
                json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                encoding="utf-8")
            rep = var.ab_report(led)
            self.assertEqual(rep["generated"], 0)
            self.assertEqual(len(rep["by_script_variant"]), 1)
            row = rep["by_script_variant"][0]
            self.assertEqual(row["generated"], 0)
            self.assertEqual(row["metrics"]["uploaded"]["mean"], 1.0)
            self.assertEqual(row["metrics"]["views"]["mean"], 500.0)
            self.assertEqual(row["first_ts"], "2026-12-11T00:00:00+00:00")
            text = var.format_ab_report(rep, by="script")
            self.assertIn("| seedAAA | uploaded | 0 |", text)
            self.assertIn("views=500", text)

    def test_missing_and_empty_ledger(self):
        with tempfile.TemporaryDirectory() as td:
            rep = var.ab_report(Path(td) / "missing.jsonl")
            self.assertEqual(rep["generated"], 0)
            self.assertEqual(rep["by_variant"], [])
            self.assertIn("generated: 0", var.format_ab_report(rep))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg required")
    def test_legacy_note_falls_back_to_file_size_and_duration(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            mp4 = d / "legacy.mp4"
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                            "testsrc2=size=360x640:rate=30:duration=2",
                            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                            "-shortest", str(mp4)], check=True, capture_output=True)
            led = d / "ab.jsonl"
            led.write_text(json.dumps(_rec(
                "2026-12-11T00:00:00+00:00", "s1:classic-A",
                note=f"style=classic hook=A hook_text=X out={mp4} dialogues=2"),
                ensure_ascii=False) + "\n", encoding="utf-8")
            rep = var.ab_report(led)
            row = rep["by_variant"][0]
            self.assertEqual(row["size"]["mean"], float(mp4.stat().st_size))
            self.assertAlmostEqual(row["duration"]["mean"], 2.0, delta=0.2)

    def test_format_by_script_detail_table(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            led = d / "ab2.jsonl"
            rows = [
                _rec("2026-12-11T00:00:00+00:00", "scriptBBB:karaoke-B",
                     note="style=karaoke hook=B hook_text=Y out=/no/d.mp4 dialogues=2 duration=6.0 size=5000"),
                _rec("2026-12-11T01:00:00+00:00", "scriptBBB:karaoke-B",
                     metric="views", value=98765.0),
                _rec("2026-12-11T02:00:00+00:00", "scriptBBB:karaoke-B",
                     metric="likes", value=321.0),
            ] + json.loads("[" + Path(self._ledger(d)).read_text(encoding="utf-8").splitlines()[0] + "]")
            led.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                           encoding="utf-8")
            rep = var.ab_report(led)
            text = var.format_ab_report(rep, by="script")
            self.assertIn("- by: script", text)
            self.assertIn("| script | variant |", text)
            self.assertIn("| scriptBBB | karaoke-B | 1 |", text)
            self.assertIn("views=98765 (98765-98765, n=1)", text)
            self.assertIn("likes=321 (321-321, n=1)", text)
            self.assertIn("| scriptAAA | classic-A | 1 |", text)
            # default stays variant rollup, and bad axis is rejected
            self.assertIn("| variant |", var.format_ab_report(rep))
            with self.assertRaises(ValueError):
                var.format_ab_report(rep, by="bogus")
            # CLI --by script (table) and --by script --format json
            buf = _io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["ab-report", "--ledger", str(led), "--by", "script"])
            self.assertEqual(rc, 0)
            self.assertIn("| scriptBBB | karaoke-B | 1 |", buf.getvalue())
            buf = _io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["ab-report", "--ledger", str(led),
                               "--by", "script", "--format", "json"])
            self.assertEqual(rc, 0)
            got = json.loads(buf.getvalue())
            self.assertEqual(got["by_script_variant"][0]["script_id"], "scriptAAA")

    def test_cli_table_json_and_out_file(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            led = self._ledger(d)
            buf = _io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["ab-report", "--ledger", str(led)])
            self.assertEqual(rc, 0)
            self.assertIn("| classic-A | 2 |", buf.getvalue())
            out = d / "rep.md"
            buf = _io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["ab-report", "--ledger", str(led),
                               "--ledger", str(d / "missing.jsonl"),
                               "--format", "json", "--out", str(out)])
            self.assertEqual(rc, 0)
            got = json.loads(buf.getvalue())
            self.assertEqual(got["generated"], 3)
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["generated"], 3)


if __name__ == "__main__":
    unittest.main()
