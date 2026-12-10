# patches/ — SmartAILife shorts_generator への rich-shorts 統合パッチ（V9）

本ディレクトリのパッチは**適用しないためのもの**です。既存生成器本体
（`/home/miner/apps/SmartAILife/tools/shorts_generator/`）は変更していません。

## 内容

| ファイル | 内容 |
|---|---|
| `0001-rich-shorts-integration.patch` | `tools/shorts_generator/generator.py` への3ハンク（ヘルパー追加／`return` 前のフック／CLI `--rich-shorts`）。sha256 `23ba9c117b1135046b84938fdb12bf74faf7eeb33a911adb44e78d592f772916` |
| `verify_offline.py` | オフライン検証ハーネス（実 generator をスクラッチコピーで3通り実行し数値比較）。`edge_tts` はローカル sine のスタブに差し替え、ネットワーク・有料APIなし |
| `VERIFICATION.md` | 2026-12-11 の検証記録（数値） |

パッチ対象の生成器 sha256（検証時点）:
`6913cf56e6602eef03210e513b6c0f8ee34a663668b009e74e83e21bca132fc4`
（`/home/miner/apps/SmartAILife/tools/shorts_generator/generator.py`、HEAD 側作業ツリーと同一・未変更）

## 仕様

- **既定 OFF**。`RICH_SHORTS_INTEGRATION` が未設定／`0`／`off` 等のときは
  rich-shorts を import せず、戻り値・出力先・画質すべて従来と同一。
- **ON** (`1` / `true` / `yes` / `on`): 最終連結後の mp4 に対して
  `rich_shorts.enrich.enhance(..., burn_captions=False, burn_overlays=False)`
  を後付けし、`<id>_rich.mp4` を生成してそれを `generate_shorts` の戻り値にする。
  - 生成器出力はカード画像内に字幕・テロップが焼き込み済みのため二重焼き付けを避ける
    （V4b の確立形）。残る差分はプログレスバー・loudnorm再適用・48kHz/faststart再エンコード。
  - `RICH_SHORTS_PUNCH_IN=1` でシーン境界パンチイン＋クロスフェードも有効化。
  - 挿入先パスは `RICH_SHORTS_PATH`（既定 `~/oss/rich-shorts/src`）。
- CLI `--rich-shorts` は環境変数を `1` にする糖衣（同等）。

## 適用方法（必要なときだけ、手動で）

```bash
cd /home/miner/apps/SmartAILife
git apply --check ~/oss/rich-shorts/patches/0001-rich-shorts-integration.patch
git apply ~/oss/rich-shorts/patches/0001-rich-shorts-integration.patch
# 無効化はいつでも環境変数なしで可能。戻す場合:
git apply -R ~/oss/rich-shorts/patches/0001-rich-shorts-integration.patch
```

`patch -p1` でも適用可能（検証済み）。

## 再検証

```bash
cd ~/oss/rich-shorts
python3 patches/verify_offline.py --keep   # スクラッチに3ツリーを作り数値比較JSONを出す
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

検証数値は `VERIFICATION.md`。
