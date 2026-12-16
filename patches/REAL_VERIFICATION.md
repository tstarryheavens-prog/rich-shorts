# 実台本検証（統合パッチ ON/OFF）

V9スタブ検証に加え、SmartAILife実台本（4シーン・intro・実ラボBGM）で等価性・画質・処理時間・サイズを実測。

| 台本 | 時間(s) | サイズ(MB) | 処理時間(s) base/off/on | OFF画質MAE | ON画質MAE | ON音声 | 判定 |
|---|---|---|---|---|---|---|---|
| smartailife_smartailife-llm-20261209.json | 35.60 | 1.45 | 77.4/92.8/82.2 | 0.000 | 0.250 | 48000Hz | OK |

## 判断

- 全台本で OFF==baseline・ON!=OFF・ON 48kHz: 成立
- パッチは実 generator に未適用（判断材料のみ）。適用可否は本表を材料に人間が判断。
