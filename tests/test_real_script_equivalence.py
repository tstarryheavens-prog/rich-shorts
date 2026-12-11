"""V9 統合パッチの実台本等価性検証テスト。

patches/verify_real_scripts.py は SmartAILife の実台本（4シーン・intro・実ラボBGM）で
baseline/OFF/ON をレンダリングし、画質・処理時間・サイズの実測表を作る。
本テストは実台本 1 本でスクリプトを実行し、判定が OK になることを検証する。

実台本・実 generator・ffmpeg が必要。存在しない場合はスキップ。
"""
import json
import os
import shutil
import subprocess
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERIFY_SCRIPT = os.path.join(REPO, "patches", "verify_real_scripts.py")
GENERATOR = os.environ.get(
    "SMARTAILIFE_GENERATOR",
    "/home/miner/apps/SmartAILife/tools/shorts_generator/generator.py")
SCRIPTS_DIR = os.environ.get(
    "SMARTAILIFE_SCRIPTS_DIR",
    "/home/miner/apps/SmartAILife/tools/shorts_generator/scripts")
# 実台本 1 本（smartailife ラボ）
TEST_SCRIPT = os.path.join(SCRIPTS_DIR, "smartailife_smartailife-llm-20261209.json")


def _ffmpeg_available():
    return shutil.which("ffmpeg") is not None


@unittest.skipUnless(_ffmpeg_available(), "ffmpeg が必要")
@unittest.skipUnless(os.path.exists(GENERATOR), "実 generator が必要")
@unittest.skipUnless(os.path.exists(TEST_SCRIPT), "実台本が必要")
class TestRealScriptEquivalence(unittest.TestCase):
    def test_verdict_ok(self):
        """実台本 1 本で verify_real_scripts を実行し、判定 OK を検証する。"""
        result = subprocess.run(
            ["python3", VERIFY_SCRIPT, "--scripts", TEST_SCRIPT],
            capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, f"スクリプト失敗:\n{result.stderr}")
        # JSON 出力をパース（JSON の後に Markdown 表が続くため、最初の空行までだけ使う）
        json_part = result.stdout.split("\n\n")[0]
        report = json.loads(json_part)
        self.assertEqual(len(report["results"]), 1)
        res = report["results"][0]
        verdict = res["verdict"]
        self.assertTrue(verdict["off_equivalent_to_baseline"],
                        "OFF が baseline と等価でない")
        self.assertTrue(verdict["on_differs_from_off"],
                        "ON が OFF と差異を示さない")
        self.assertTrue(verdict["on_is_48khz"],
                        "ON が 48kHz でない")
        # 実測値の検証
        off_vs_base = res["off_vs_baseline"]
        self.assertEqual(off_vs_base["frame_mae_mid"], 0.0,
                         "OFF の frame_mae が 0 でない")
        self.assertTrue(off_vs_base["video_framehash_equal"],
                        "OFF の framehash が baseline と異なる")
        on_vs_off = res["on_vs_off"]
        self.assertNotEqual(on_vs_off["frame_mae_mid"], 0.0,
                            "ON の frame_mae が 0（OFF と同一）")
        self.assertNotEqual(on_vs_off["sample_rate_off"], on_vs_off["sample_rate_on"],
                            "ON の sample_rate が OFF と同一")


if __name__ == "__main__":
    unittest.main()