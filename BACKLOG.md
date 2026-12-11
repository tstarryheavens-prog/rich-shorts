# rich-shorts バックログ（自律推進キュー）

上から順に1項目ずつ実装し、テストを通してコミットする。完了したら `[x]` にして日付と検証結果を残す。

## v0.1.0（完了）
- [x] 2026-12-10: 同期字幕（ASS・無音区間セグメント＋文字数比例フォールバック）、フック表示、CTAエンドカード、上部プログレスバー
- [x] 2026-12-10: composeモード（Ken Burns背景、BGMサイドチェイン・ダッキング、シーン切替ポップSE、-14 LUFS loudnorm、フェード）
- [x] 2026-12-10: enhanceモード（既存mp4への後付け＋loudnorm）
- [x] 2026-12-10: 合成テスト（compose/enhance両経路、ストリーム・尺・音量統計で検証）

## v0.2.0（accent: ピッチドロップ検出・修正）
- [x] 2026-12-10: accent-check（F0軌跡から文中の強いピッチ低下を検出、文末低下と区別して報告）
- [x] 2026-12-10: scripts/fix_accents.py（文ごとに再合成し、読点挿入・発音辞書置換の変種を再計測して最小スコアを採用。改善が小さい場合は原文を維持）

## v0.3.0（rich-long: YouTubeロング 16:9 移植）
- [x] 2026-12-10: 横型対応（1920x1080字幕サイズ=高さ基準120px・行幅活用、プログレスバー下部配置、CTAエンドカード8秒）
- [x] 2026-12-10: 縦型で培った全ノウハウを横型にも適用（一文一塊・文節改行・禁則・商品名保護・強調色＋拡大・せり上がり/ポップモーション・最大文字サイズ探索・アクセント検出/修正・発音辞書）

## 欠陥修正（V4b: 既焼き字幕との二重表示）— 独立項目
- [x] 2026-12-11: enhanceに `--no-burn-captions`（ASS字幕の焼き付け無効化）／`--no-burn-overlays`（フック・CTAの焼き付け無効化）を追加。既定は従来どおり焼き付け有効、無効化時もloudnorm・プログレスバー・48kHz/faststartは維持し、戻り値に `burn_captions`/`burn_overlays`/`caption_dialogues` を返す。テスト追加（フィルタチェーンの構成検証＋API/CLI実レンダー）で全7件通過。V4と同一台本（`n11ceaf653bb5`、generator中間物sha256一致品を入力）で再レンダーし検証: 既定ASS Dialogue 9件→無効化時0件、映像チェーン `subtitles=` 1→0・`drawtext=` 3→0・CTA暗転1→0（プログレス区画20は維持）、25s抽出フレーム `renders/v4b_frame.jpg` で二重表示解消を確認（V4版25sフレームと対比）。出力 `renders/v4b_n11ceaf653bb5.mp4`（51.549s、h264 1080x1920、aac 48kHz/2ch、faststart有）

## 次段（未着手）
- [x] 2026-12-11: 単語単位カラオケ字幕: `captions.make_ass(karaoke=True, word_timings=...)` で文節単位ASS `\kf` 生成。TTSタイムスタンプは `word`/`text`・`start`/`start_time`/`offset`・`end`/`end_time`/`duration` の揺れと `segments[].words` 形式に対応し、連結テキスト一致時は文字オフセット補間で文節区間に割り当て（不一致時は区間境界のみ実時間）。タイムスタンプ無しは既存の文字数比例フォールバックを文節単位に推定。API（`enrich.enhance/compose` の `karaoke`/`word_timings`、台本埋め込み `word_timings`/`karaoke:true` も可）・CLI（`--karaoke`/`--word-timings`）に組み込み、戻り値に `karaoke`/`word_timing_count` を追加。検証: `tests/test_karaoke.py` 追加で全12件通過（`\kf` 合計=区間100分の1秒・実時間反映、API/CLI/compose実レンダー）、実フレームでハイライト色遷移を確認（0.7s黄色画素3965→3.0s 290・白色化）
- [x] 2026-12-11: シーン境界パンチインズーム＋クロスフェード: `enhance`/`compose` に `punch_in`（API）／`--punch-in`（CLI）／台本JSON `"punch_in": true` を追加（既定OFFで従来チェーン不変）。ON時は各シーン境界で中央zoompanパンチイン（`punch_zoom` 既定+12%、0.12秒で立ち上げ0.9秒で減衰）＋境界中心のクロスフェードディップ（`crossfade_sec` 既定0.30秒。単一ストリームのためfade out→in直列ではなくgeq係数方式。戻り値に `punch_in`/`punch_zoom`/`crossfade_sec`/`transition_boundaries`）。検証: `tests/test_punch.py` 追加で全17件通過。実レンダー（540x960・6秒・境界3.0秒）でOFF対比: 境界外0.5秒MAE 0.315（従来動作維持）、境界中心は輝度127.19→2.48・MAE 124.7（クロスフェード）、境界+0.3秒は輝度128.45→129.02でMAE 22.3（ズームのみで画素移動）
- [x] 2026-12-11: サムネイル書き出し（ベストフレーム＋タイトル焼き付け）と .srt 側車ファイル、概要欄テンプレート（UTM付きURL・ハッシュタグ）生成: 新規 `publish.py`（候補=シーン中央フレームを鮮明さ採点しCTA終盤を除外、タイトルは半透明帯＋白抜きで自動縮小・最大3行焼き付け／`add_utm` は既存クエリ・フラグメント保持しutm_*を置換／ハッシュタグ正規化・重複除去・`#Shorts`自動付加／概要欄はタイトル＋本文＋出典URL＋タグ）。`captions.make_srt`（1文1キュー、CTAクリップなしの全尺版）と `enhance`/`compose` の `srt`/`thumbnail`/`description` 引数（既定OFF、戻り値に `srt_cues`/`thumbnail_time`/`thumbnail_score`/`description_url`/`hashtags` 等）、CLI `--srt`/`--thumbnail`/`--description` 系と単体サブコマンド `thumbnail`/`srt`/`description` を追加。検証: `tests/test_publish.py` 追加で全25件通過（黒フレーム半分 vs testsrc2半分で後者を選定、SRT時刻・UTM置換・概要欄・API/CLI実レンダー）。実レンダー（540x960・6秒）実測: サムネイル `renders/v7_rich_thumb.jpg` 98,422B・540x960・採用時刻1.552秒（候補1.552秒=8.5593 / 3.353秒=7.4249）、タイトル帯平均輝度96.23（無印126.74）で焼き付け確認、`.srt` 2キュー155B（最終キュー `00:00:06,000` まで全尺）、概要欄284B（`utm_source=youtube&utm_medium=shorts&utm_campaign=v7-verify`・`#蓄電池 #電気代 #Shorts`）
- [x] 2026-12-11: A/Bバリアント（字幕スタイル2種・フック文言2種）の生成と比較用台帳連携（site-revenue-tools の ledger 形式）: 新規 `variants.py`（`build_variants` が同一台本から classic/karaoke × フックA/B の4仕様を展開。フックは明示指定＞台本 `ab_hooks`等＞導出（A=タイトル/B=初出文）／`enhance_variants` が各仕様を `enrich.enhance(caption_style=/hook_text=)` で実レンダーし成功後に台帳へ1行ずつ追記）。比較台帳は site-revenue-tools と同一の6キーJSONL（`ts/kind/name/metric/value/note`、`kind=shorts-ab`、`name=<台本ID>:<バリアントID>`、`metric=generated`）で、相手側 `ledger.load/summary` をそのまま適用可能。単体用に `enhance`/`compose` へ `hook_text`/`caption_style`（API・CLI `--hook-text`/`--caption-style`、戻り値 `caption_style`/`hook_text`）とCLI `ab-variants` サブコマンドを追加。検証: `tests/test_variants.py` 追加で全32件通過（4バリアント展開・台帳6キー/1行ずつ/summary集計・ASSの `\kf` 有無差・API/CLI実レンダーで4出力sha256相異）。実測（360x640・3秒・台本ID `ab683a318cdb`）: バリアント4件（classic-A 368,403B / classic-B 378,670B / karaoke-A 373,478B / karaoke-B 383,310B、各Dialogue 2件）、台帳4行（988B）を site-revenue-tools 本体の `ledger.load/summary` で読み4件集計できることを確認
- [x] 2026-12-11: 既存生成器（SmartAILife tools/shorts_generator）への統合パッチを `patches/` 以下に作成（未適用。本体 sha256 `6913cf56…` 前後不変）: `0001-rich-shorts-integration.patch`（3ハンク＝環境変数ゲートヘルパー／最終連結後の戻り値フック／CLI `--rich-shorts`）。既定OFF（`RICH_SHORTS_INTEGRATION=1|true|yes|on` のときだけ有効化、OFF時は import もせず同一動作）、ON時は `enrich.enhance(burn_captions=False, burn_overlays=False)`（generator出力の焼き込み済み字幕・テロップとの二重焼き付け回避、V4b形）で `<id>_rich.mp4` を返し、`RICH_SHORTS_PUNCH_IN=1` でパンチインも可。`git apply`／`patch -p1` 両対応・逆適用可を確認。検証: `patches/verify_offline.py`（edge_ttsをローカルsineスタブ化、BGMなし）で実generatorをスクラッチコピー3通り（baseline無印／off／on）同一台本1本（id `v9verify`・2シーン）で実行しexit 0。OFFはbaselineと**ファイルsha256完全一致**（`5746613c…`・118,276B両者、映像framehash 61件・音声89件md5一致、probe一致、尺差0.000s、t=0.5/1.7sフレームMAE 0.0、mean_volume差0.0dB）。ONは差分+2,973B（121,249B）・尺差0.001s・44100→48000Hz・t=1.7s上部20行MAE 18.2637（全画面0.2893、プログレスバー集中）・mean_volume -16.4→-16.3dB。記録は `patches/VERIFICATION.md`（手順は `patches/README.md`）。テストに `tests/test_integration_patch.py`（パッチ適用・ゲート解析・OFF純無効・ON小クリップ後付け）を追加し全35件通過
- [x] 2026-12-11: プラットフォーム別セーフゾーン・プリセット（Shorts / TikTok / Reels のUI回避マージン差分）: `captions.SAFE_ZONES`（shorts=上10%・下28%・右15%・左4.5%、tiktok=上15%・下32%・右18%・左4.5%、reels=上17%・下27%・右14%・左4.5%）と `SafeZone`/`resolve_safe_zone`（別名・カスタムdict・未知値エラー）を追加。`make_ass(safe_zone=)` で字幕アンカーを下部UI上へ・中心を安全領域中心へ・MarginL/Rと折り返し幅を安全幅に（karaokeも同経路）、`enhance`/`compose` の `safe_zone=`（台本 `safe_zone`/`platform` でも可、戻り値 `safe_zone`/`safe_margins`）とCLI `--safe-zone`（enhance/compose/ab-variants）で配線。フックは上部バー下（top+6%）＋安全幅中央寄せ、CTAラベル/URLは安全幅フィット＋中央寄せ（高さh*0.42/0.52は全プリセット安全帯内のため不変）。プリセットは縦型専用で横型では無効化。**既定なし＝従来動作不変**を旧版captions.pyとのASSバイト一致（sha256 `90e50dcb014b…`・1,380B、karaoke時も一致）で確認。検証: `tests/test_safezone.py` 追加で全46件通過（プリセット値・別名・ASS Margin/move実測＝tiktok 540x960でMarginL/R/V=24/97/307・move中心(233,653) vs 既定(270,768)、video chainの式、API/CLI/compose実レンダー、台本埋め込みと `none` 上書き）。実測（540x960・6秒・既定vs tiktok）: t=0.5s MAE 7.440 / t=1.0s 7.428 / t=2.0s 3.569 / t=5.5s 2.410 でフック・字幕・CTAの配置差を確認、戻り値マージン tiktok={left24,right97,top144,bottom307,safe_width419,cx233}

## 次段2（2026-12-11追加・未着手）
- [x] 2026-12-11: shorts_generator統合パッチの実台本検証: V9はスタブ台本のみの検証だった。実台本3本でパッチON/OFFを各レンダーし、画質指標・処理時間・サイズの実測表を作成して「適用すべきか」の判断資料にする（パッチ自体の適用は行わない）。新規 `patches/verify_real_scripts.py`（実台本3本 smartailife/nanbyo/aichi-high で baseline/OFF/ON をスクラップコピーへレンダー。edge_tts は sine スタブでネットワーク依存遮断、Veo 背景は未コピー＝通常背景フォールバックで統一）。実測表: 各台本 5.12s・0.43〜0.49MB・処理時間 base/off/on 約2.0/2.2/2.8s。OFF は baseline と等価（frame_mae 0.000・framehash 153件一致）。ON は OFF と差異（frame_mae 0.257〜0.323・framehash 不一致・44100→48000Hz）。判定は3本とも OK（OFF=baseline・ON≠OFF・ON 48kHz）。テストに `tests/test_real_script_equivalence.py`（実台本1本でスクリプト実行し判定 OK・実測値検証）を追加し全47件通過
- [ ] compose複合検証: カラオケ字幕+セーフゾーン(shorts)を同時に有効化したcomposeを実音声(単体ナレーションwav)でレンダー検証する。CC0実証で見つかった「完成ミックス音声の流用によるBGM二重化」を避ける標準手順をREADMEに明記する
- [ ] A/B台帳の集計レポート: site-revenue-toolsのledger形式で蓄積されたshorts-ab行を集計し、バリアント別の生成数・尺・サイズ・Dialogue数を表形式レポートとして出力できるコマンド/スクリプトを追加する

## 運用ルール（自律推進時）
- 変更範囲は本リポジトリ内に限る（既存生成器本体・YouTubeアップロード・有料API呼び出しは禁止）
- 各項目はテスト付きで完了とする。テストが書けない項目は着手せず理由を記録する
- 1回の自律実行で1項目まで。終わったらBACKLOGを更新してコミット・pushする
