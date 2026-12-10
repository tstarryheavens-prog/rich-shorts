# V9 オフライン検証記録（2026-12-11）

`patches/verify_offline.py` で、実 `generator.py` をスクラッチへ3コピー
（baseline=無印／off=パッチ適用+フラグOFF／on=パッチ適用+`RICH_SHORTS_INTEGRATION=1`）
し、同一台本1本（id `v9verify`、2シーン、generator形式 `narration`）で実行。
`edge_tts` はローカル sine（1.0秒）スタブに差し替え、BGMは `SHORTS_ALLOW_NO_BGM=1`
で無し、ネットワーク・有料API・アップロード・サーバー起動なし。
SmartAILife 本体は未変更（検証前後で sha256 一致、下記）。

- 対象 generator sha256: `6913cf56e6602eef03210e513b6c0f8ee34a663668b009e74e83e21bca132fc4`
- パッチ sha256: `23ba9c117b1135046b84938fdb12bf74faf7eeb33a911adb44e78d592f772916`
- 戻り値: baseline/off = `.../output/v9verify.mp4`、on = `.../output/v9verify_rich.mp4`

## 生成物サマリー

| 区分 | bytes | 尺(s) | ファイルsha256（先頭16） | 映像framehash数/md5（先頭12） | 音声framehash数/md5（先頭12） | 音響 | mean/max volume |
|---|---|---|---|---|---|---|---|
| baseline | 118,276 | 2.067 | `5746613cf527ccfb` | 61 / `02a216e6461c` | 89 / `b6bd5e09ca03` | aac 44100Hz 2ch | -16.4 / -3.3 dB |
| off | 118,276 | 2.067 | `5746613cf527ccfb` | 61 / `02a216e6461c` | 89 / `b6bd5e09ca03` | aac 44100Hz 2ch | -16.4 / -3.3 dB |
| on | 121,249 | 2.066 | `7330941504fce03a` | 61 / `5c32b1b160c2` | 97 / `b3d5b3dc07c6` | aac 48000Hz 2ch | -16.3 / -3.2 dB |

全区分とも h264 1080x1920 30/1 yuv420p。

## OFF vs baseline（同等性）

- **ファイル sha256 が完全一致**（`5746613c…e17ed`、118,276B 両者同一）
- 映像/音声デコード framehash（SHA256列）md5一致: 映像 `02a216e6461c98c309d2aca63f21c528`（61フレーム）、音声 `b6bd5e09ca03cbedd42b2eaa95d1dc09`（89フレーム）
- probe ストリーム一致（codec/解像度/fps/pix_fmt/sample_rate/channels）、尺差 0.000s
- フレームMAE: t=0.5s 全画面 0.0・上部20行 0.0／t=1.7s 全画面 0.0・上部20行 0.0
- volumedetect: mean_volume 差 0.0 dB

→ フラグOFF時は従来動作と同一（生成物バイト一致）。

## ON vs off（差分）

- 映像 framehash 不一致（プログレスバー焼き付け＋再エンコード）、音声も 48kHz 化で不一致
- フレームMAE: t=0.5s 全画面 0.1478・上部20行 5.4273／t=1.7s 全画面 0.2893・上部20行 **18.2637**
  （差分は上部プログレスバーに集中し、経過とともに増大＝設計どおり）
- 尺差 0.001s（2.067→2.066s）、サイズ差 +2,973B（118,276→121,249B）
- sample_rate 44100→48000Hz、mean_volume -16.4→-16.3dB（loudnorm再適用）

→ ON時は意図した後付け（プログレスバー・48kHz/faststart・loudnorm再適用）だけが差分として現れる。

## 判定

- `off_equivalent_to_baseline`: **true**
- `on_differs_from_off`: **true**
- verify スクリプト exit code 0（2026-12-11、run2）。生JSONは検証ツリーの `VERIFICATION.json`。

## テスト

- `tests/test_integration_patch.py` 追加（パッチ適用・環境変数ゲート・OFF純無効・ON小クリップ後付け）
- 全件: `PYTHONPATH=src python3 -m unittest discover -s tests -v` の結果は BACKLOG 参照
