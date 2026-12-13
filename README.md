# rich-shorts

YouTube Shorts（縦動画）をリッチにする後処理／合成レイヤー。Python 3.10+、標準ライブラリ＋ffmpegのみ。

既存の生成器（カード画像＋ナレーション合成＋BGMミックス）はそのまま活かし、本ツールは「質感」を足す。

## Features (v0.1.0)

- **同期字幕**: 台本JSONのシーン文を、ナレーション音声の無音区間で区切ったタイミングに焼き付け（ASS）。声ナシの既存mp4には文字数比例で配置。ShortsのUIに被らない下限マージン＋右レール回避の左右マージン入り
- **カラオケ字幕**: `--karaoke` で文節単位のハイライト（ASS `\kf`）。TTSタイムスタンプJSONがあれば実時間、無ければ文字数比例で推定
- **フック表示**: 冒頭2秒にタイトルを大きく表示してフェードアウト
- **CTAエンドカード**: 最後2.5秒に半透明パネル＋ラベル＋出典URLを表示
- **プログレスバー**: 上部に経過バー
- **音の質感（compose）**: BGMをサイドチェインでナレーション下にダッキング、シーン切替にポップSE、-14 LUFS loudnorm、イン/アウトフェード
- **動き（compose）**: 背景に緩やかなズーム（Ken Burns）
- **シーン境界の演出（任意・既定OFF）**: `--punch-in` で各シーン境界に中央パンチインズーム（+12%を0.12秒で立ち上げ0.9秒で戻す）とクロスフェード（境界中心の0.30秒ディップ。単一ストリーム向けのgeq係数方式）を行います。`enhance` / `compose` 両対応、台本JSONの `"punch_in": true` でも有効化できます。量は `--punch-zoom` / `--crossfade-seconds` で調整（0で各要素のみ無効化）

## Usage

```bash
# 既存のレンダー済みショートをリッチ化
rich-shorts enhance --input short.mp4 --script script.json \
  --out short_rich.mp4 --source-url https://example.com/articles/foo

# 吹き出し字幕・フック・CTAが既に焼かれている生成器出力には、二重表示を避けるため
# 字幕とオーバーレイの焼き付けを無効化する（loudnorm・プログレスバー・48kHz/faststartは有効）
rich-shorts enhance --input short.mp4 --script script.json --out short_rich.mp4 \
  --no-burn-captions --no-burn-overlays

# 背景＋音声＋BGMからフルコンポーズ
rich-shorts compose --bg bg.mp4 --voice narration.wav --bgm lab.loop.wav \
  --script script.json --out short_rich.mp4
```

台本JSONは `{"title": "...", "scenes": [{"narration": "..."}, ...]}` 形式（`spoken_narration` も可）。

## Karaoke captions（単語単位ハイライト）

`--karaoke` を付けると、読まれている文節がASSの `\kf` で順にハイライト（黄色から白へ塗りつぶし）される字幕になります。`enhance` / `compose` の両方で使え、APIでは `karaoke=True` です。

```bash
# タイムスタンプ無し: 既存の文字数比例フォールバックで文節区間を推定
rich-shorts enhance --input short.mp4 --script script.json --out short_rich.mp4 --karaoke

# TTSのタイムスタンプJSONを渡す（実時間でハイライト。--karaoke は自動で有効化）
rich-shorts compose --bg bg.mp4 --voice narration.wav --bgm lab.loop.wav \
  --script script.json --out short_rich.mp4 --word-timings timings.json
```

タイムスタンプJSONは単語ごとの開始・終了秒のリストです。キーは `word`/`text`、`start`/`start_time`/`offset`、`end`/`end_time`/`duration` の揺れと、faster-whisper / Irodori 系の `{"segments": [{"words": [...]}]}` 形式に対応します。

```json
[{"word": "今日は", "start": 0.2, "end": 1.2},
 {"word": "良い天気", "start": 1.2, "end": 3.0},
 {"word": "です。", "start": 3.0, "end": 4.0}]
```

台本JSONのトップレベルに `"word_timings": [...]`（または `"wordTimestamps"`）を埋め込むか `"karaoke": true` を付けても同じ効果です。TTS側の単語分割が文節とずれていても、連結テキストが一致する場合は文字オフセットで補間して文節区間に割り当てます（読み仮名などテキストが一致しない場合は区間境界だけ実時間を使います）。戻り値の `karaoke` / `word_timing_count`（推定のみの場合は0）で確認できます。

フォントは丸みのある崩した感じの **Zen Maru Gothic Bold**（同梱・OFL、`assets/fonts/`）を既定とし、ASSのフォント名解決には fontconfig が使われます（同梱フォントを `~/.local/share/fonts` 等へ入れて `fc-cache` してください）。`--font` / `RICH_SHORTS_FONT` で差し替え可能です。

## composeへの音声の渡し方（BGM二重化の回避・標準手順）

`compose` は `--voice`（ナレーション）と `--bgm`（ラボテーマloop等）を別々に受け、内部でサイドチェイン・ダッキングして混ぜます。**`--voice` には単体ナレーションwavだけを渡してください**。完成ミックス済みのmp4から抽出した音声を渡すと、その音声に既に入っているBGMの上に `--bgm` が重なり、BGMが二重に聞こえます（CC0 compose実証で確認した欠陥）。

1. ナレーション単体wavを用意する: TTSの出力wav、または生成器の中間物（最終ミックス前の音声）。edge-tts等で新規合成する場合はテキストから直接合成し、BGMを混ぜない。
2. 単体かどうかを実測で確かめる: 単体ナレーションは文間に無音があるため、`silencedetect=noise=-45dB:d=0.5` で無音区間が検出されます（ミックス済み音声はBGMが下に敷かれ無音区間0件になります）。逆に無音0件の音声を `--voice` に使う場合はミックス済みを疑うこと。
3. `--bgm` には音声とは別ファイルのテーマloopを渡す（音声ファイルをBGMに流用しない。テストのスタブでも別ファイルにする）。
4. レンダー後は戻り値 `karaoke` / `safe_zone` / `safe_margins` と、ffprobe（48kHz）＋無音区間0件（BGMが下に入っている証拠）で確認する。

カラオケ字幕とセーフゾーンの複合（`--karaoke --safe-zone shorts`）もこの手順で検証済み: ASSに `\kf` が入り、字幕アンカーがShortsの安全帯（下部28%・右端15%回避）へ移動します（検証: `tests/test_compose_combo.py`、実レンダーQC表はプロジェクト側レポート参照）。

## Accent check / fix

TTSの文中でピッチが不自然に落ちる箇所（例：電気代の「だ」で下がる）を検出できます。

```bash
rich-shorts accent-check --voice voice.wav --script script.json
# 固定を試す（edge-tts が必要。文ごとに再合成してドロップ最小の読み方を選ぶ）
python3 scripts/fix_accents.py --script script.json --out voice_fixed.wav \
    --fixes fixes.json   # {"電気代": "でんきだい", "DR": "ディーアール"} 形式の上書き辞書
```

検出は自己相関F0の中央値平滑＋局所基準（70パーセンタイル）比で、文末の自然な低下には `sentence_final` フラグが付きます。修正は読点挿入と発音辞書の置換を再合成して再計測し、スコアが明確に改善した文だけ採用します。

## Long-form (16:9, YouTubeロング)

縦型と同じノウハウを横型にも適用できます。`--width 1920 --height 1080` を指定するだけです
（字幕サイズは高さ基準で自動調整され、プログレスバーは下部、CTAエンドカードは8秒になります）。

```bash
rich-shorts compose --bg bg.mp4 --voice narration.wav --bgm lab.loop.wav \
  --script script.json --out long.mp4 --width 1920 --height 1080 \
  --source-url https://example.com/articles/foo
```

## Publish artifacts（サムネイル・.srt・概要欄）

レンダーのついでに、公開時に必要な3点を出力側に書き出せます（いずれも既定OFF、APIでは `srt=` / `thumbnail=` / `description=`）。

```bash
rich-shorts enhance --input short.mp4 --script script.json --out short_rich.mp4 \
  --source-url https://example.com/articles/foo \
  --srt --thumbnail --description \
  --hashtags "蓄電池,電気代" --utm-campaign v7
# -> short_rich.srt / short_rich_thumb.jpg / short_rich.description.txt
```

- **サムネイル**: シーン中央候補フレームを鮮明さ（隣接画素差＋分散、黒つぶれ/白飛ばし減衰）で採点し、最良フレームにタイトルを焼き付けます（半透明帯＋白抜き、幅92%に自動縮小・最大3行。CTA終盤は候補から除外）。既存動画だけに単体でも使えます: `rich-shorts thumbnail --input short.mp4 --out thumb.jpg --title "タイトル"`（`--at` で時刻固定、`--script` でシーン中央候補）。
- **.srt側車**: 字幕タイミングのまま1文1キューで書き出します（CTAでクリップしない全尺版）。単体: `rich-shorts srt --input short.mp4 --script script.json`
- **概要欄テンプレート**: タイトル＋本文（台本の `description` フィールドがあれば優先、無ければシーン文結合）＋「出典: UTM付きURL」＋ハッシュタグ。URLには `utm_source=youtube` / `utm_medium=shorts`（＋任意の `utm_campaign` / `utm_content`）が付き、既存クエリとフラグメントは保持されます。タグは台本の `hashtags` / `tags` か `--hashtags` / `--hashtag`（重複除去・`#Shorts` 自動付加）。単体: `rich-shorts description --script script.json --source-url https://...`

戻り値の `srt` / `srt_cues` / `thumbnail` / `thumbnail_time` / `thumbnail_score` / `thumbnail_candidates` / `description` / `description_url` / `hashtags` で確認できます。

## A/Bバリアント（字幕スタイル2種 × フック文言2種）

同一台本から字幕スタイル2種（`classic`＝通常字幕／`karaoke`＝`\kf`ハイライト）とフック文言2種の組み合わせ4バリアントをレンダーし、比較用台帳へ1バリアント1行ずつ記録します。

```bash
rich-shorts ab-variants --input short.mp4 --script script.json --out-dir ab/ \
  --hook "電気代ゼロの仕組み" --hook "停電でも暮らせる家"
# -> ab/short_classic-A.mp4 / short_classic-B.mp4 / short_karaoke-A.mp4 / short_karaoke-B.mp4
# 台帳は既定 ab/ab_ledger.jsonl（--ledger で変更可）
```

- **フック文言**: `--hook` を2件指定するか、台本JSONの `ab_hooks`／`hooks`／`hook_variants`、無ければ導出（A=タイトル、B=初出文。重なる場合は疑問形に変形して相異化）を使います。
- **台帳形式**: site-revenue-tools の実験台帳と同一の6キーJSONL（`ts/kind/name/metric/value/note`）で、`kind=shorts-ab`、`name=<台本sha256先頭12桁>:<バリアントID>`、`metric=generated`、`value=1.0`、`note` にスタイル・フック・出力先・Dialogue数・尺・サイズ（`size=`、V12以降）を記録します。そのまま相手側の `ledger.load/summary` で集計でき、後から同一 `name` で `views` 等の実績行を追加すれば比較できます（台帳は追記専用）。
- **集計レポート（V12/V13）**: `rich-shorts ab-report --ledger ab_ledger.jsonl [--ledger 他台帳 …] [--out report.md] [--format table|json] [--by variant|script]`。`shorts-ab` 行をバリアント別（既定、`--by variant`）に集計し、生成数・尺・サイズ・Dialogue数（平均/min-max/n）・最終tsをMarkdown表（既定）かJSONで出力します。`--by script` では台本×バリアントの詳細表になり、views等の他metricも各行の `metrics` 列に集計して表示します。値の優先順位は note 記録値 → `out=` ファイル実測（サイズはstat、尺はffprobe）で、`size=` が無い旧台帳でも集計できます。`variants.ab_report()` / `format_ab_report(report, by=...)` がAPIです。JSONには台本別内訳（`by_script_variant`、views等の他metric集計付き）と行別明細（`records`）も入ります。
- **単体レンダー**: `enhance`／`compose` の `--hook-text`／`--caption-style`（APIは `hook_text=`／`caption_style=`）でも1バリアントだけ焼けます。戻り値に `caption_style`／`hook_text` が含まれます。

## プラットフォーム別セーフゾーン（V10）

`--safe-zone shorts|tiktok|reels`（APIは `safe_zone=`、台本JSONの `"safe_zone"` / `"platform"` でも可）で、各プラットフォームの再生UIが被る領域を避けて字幕・フック・CTAを配置できます。**既定は無し**で、従来レイアウト（字幕アンカー下端h//5・中央、フックh*0.16、CTA中央・幅92%フィット）と寸分違わず同じ出力になります。

```bash
rich-shorts enhance --input short.mp4 --script script.json --out short_rich.mp4 \
  --safe-zone tiktok --source-url https://example.com/articles/foo
```

| プリセット | 上部バー | 下部UI | 右レール | 左 |
|---|---|---|---|---|
| `shorts`（YouTube Shorts） | 10% | 28% | 15% | 4.5% |
| `tiktok` | 15% | 32% | 18% | 4.5% |
| `reels`（Instagram Reels） | 17% | 27% | 14% | 4.5% |

- **字幕**: ASSのMarginL/Rが左右予約に、`\move`アンカーが下部UIの上（旧h//5とプリセット下部の大きい方）、中心が安全領域の中心に、折り返し・フィット幅が安全幅になります（karaoke時も同じ）。
- **フック**: 上部バーの下（top+6%）に下がり、安全幅で中央寄せ・自動縮小。
- **CTA**: ラベル・URLが安全幅で中央寄せ・自動縮小（高さ位置h*0.42/0.52は全プリセットの安全帯内なので不変）。
- プリセットは縦型専用で、横型（16:9）では無効化され従来レイアウトになります。戻り値の `safe_zone` / `safe_margins`（ピクセル値）で解決結果を確認できます。`--safe-zone none` は台本指定より優先して無効化します。

## Anime layer（Yopi式アニメ表現）

「YopiのPCアトリエ」系の、キャラをデフォルメして動かし、台詞と動くスライドで見せる表現を、既存の生成器出力への後付けレイヤーとして再現する (`src/rich_shorts/anime.py`)。他チャンネルの素材・キャラは使わず、当社公式キャラの既存表情イラストだけで構成する。

```bash
rich-shorts anime --input short.mp4 --spec anime_spec.json --out short_anime.mp4
```

仕様JSONは `{"duration": 秒, "fps": 24, "tracks": [...], "slides": [...]}`。

- **track**: `image`（表情PNG）/`x`,`y`（1080x1920基準の中心）/`size`（幅px）/`motion`（`pop_in`/`pop_in_idle`/`slide_in`/`slide_in_left`/`shake`/`jump`/`spin`/`pulse`/`talk`/`bounce`）/`deform`（`squash`=ちび化・横広縦潰し/`stretch`/`flip`）/`start`,`end`/`effect`（`question`/`surprise`/`sweat`/`anger`/`sparkle`/`heart`）/`bubble`（`text`/`speaker`/`width`/`typewriter_seconds`）
- **slide**: `start`,`end`,`title`,`points[]`,`highlight`（行番号）。パネルが横から滑り込み、箇条書きが1行ずつポップ表示され、強調行にマーカー下線スイープ+丸囲みが入る。
- **切り抜き**は3段で自動処理: 辺からのフラッドフィル（thresh30）→ 主成分フィルタ（主成分比5%未満の孤立片=影・床片を除去）→ 床トリム（下部32%の明画素と最下部12%の低彩度明灰を除去）。足元の影は自動で楕円シャドウを敷く。
- 透過PNG連番をffmpegで重畳するため、YouTube側でアルファが落ちても完成形は保持される。

### 既存生成器（generator.py）出力への統合

台本JSONから仕様を自動生成するドライバは SmartAILife 側 `tools/shorts_generator/anime_tracks.py` にある。

```bash
python3 tools/shorts_generator/anime_tracks.py <台本.json> --out spec.json
rich-shorts anime --input <生成済み.mp4> --spec spec.json --out <mp4>_anime.mp4
```

- lab→公式キャラ/表情セットの対応は `tools/shorts_generator/assets/characters.json`（`anime_tracks.py` に同内容の既定値があり、ファイルが無くても動く）。
- **既定はスライドOFF・相方OFF・吹き出しOFF**。generator出力にはカード+地の文吹き出し+CTAが既に焼かれているため、重ねると二重表示になる（実レンダーのフレーム目視で確認した欠陥）。動くスライドは素の背景動画に `--with-slides`、2キャラ会話は `--partner`、キャラの独立台詞は台本シーンの `dialogue` キーがある場合だけ出す。

## Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

ffmpeg が無い環境ではスキップされます。

## License
MIT
