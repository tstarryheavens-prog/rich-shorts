# rich-shorts

YouTube Shorts（縦動画）をリッチにする後処理／合成レイヤー。Python 3.10+、標準ライブラリ＋ffmpegのみ。

既存の生成器（カード画像＋ナレーション合成＋BGMミックス）はそのまま活かし、本ツールは「質感」を足す。

## Features (v0.1.0)

- **同期字幕**: 台本JSONのシーン文を、ナレーション音声の無音区間で区切ったタイミングに焼き付け（ASS）。声ナシの既存mp4には文字数比例で配置。ShortsのUIに被らない下限マージン＋右レール回避の左右マージン入り
- **フック表示**: 冒頭2秒にタイトルを大きく表示してフェードアウト
- **CTAエンドカード**: 最後2.5秒に半透明パネル＋ラベル＋出典URLを表示
- **プログレスバー**: 上部に経過バー
- **音の質感（compose）**: BGMをサイドチェインでナレーション下にダッキング、シーン切替にポップSE、-14 LUFS loudnorm、イン/アウトフェード
- **動き（compose）**: 背景に緩やかなズーム（Ken Burns）

## Usage

```bash
# 既存のレンダー済みショートをリッチ化
rich-shorts enhance --input short.mp4 --script script.json \
  --out short_rich.mp4 --source-url https://example.com/articles/foo

# 背景＋音声＋BGMからフルコンポーズ
rich-shorts compose --bg bg.mp4 --voice narration.wav --bgm lab.loop.wav \
  --script script.json --out short_rich.mp4
```

台本JSONは `{"title": "...", "scenes": [{"narration": "..."}, ...]}` 形式（`spoken_narration` も可）。

フォントは丸みのある崩した感じの **Zen Maru Gothic Bold**（同梱・OFL、`assets/fonts/`）を既定とし、ASSのフォント名解決には fontconfig が使われます（同梱フォントを `~/.local/share/fonts` 等へ入れて `fc-cache` してください）。`--font` / `RICH_SHORTS_FONT` で差し替え可能です。

## Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

ffmpeg が無い環境ではスキップされます。

## License
MIT
