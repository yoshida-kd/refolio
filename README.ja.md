# Refolio

**製本された本のスキャンを、字の形を変えずに、見やすく検索できる PDF にします。**

[English](README.md) · 解説: [yoshida-kd.github.io/refolio](https://yoshida-kd.github.io/refolio/ja/)

見開きで、あるいは1頁ずつスキャン・コピーした本の PDF から、読みやすい PDF を作ります。見開きは喉元で分け、
傾きを直して紙の外を切り落とし、喉元の反りを伸ばします。本全体で一つの定型の用紙に、文字の塊がどの頁でも同じ
位置に来るように置き、綴じ目の影と紙のざらつきを取ります。希望すれば、検索・コピーのための透明な文字も載せます。

コマンド（`refolio`）と [VS Code の拡張機能](vscode-extension/README.ja.md) があります。処理はすべてお使いの機械の
中で行います。

## 考え方

Refolio は字を描きません。どの処理も、画素を幾何的に動かす（分ける・回す・切る・反りを伸ばす・用紙に置く。
各段を記録するので、スキャンと結果のあいだで座標を移せます）か、なめらかな明るさの倍率を掛けるかのどちらかです。
新しい画素を作るのは超解像だけで、字が1字でも形を変えた頁は使いません（`glyph_guard`）。

## 入れ方

```bash
pip install refolio            # または uv tool install refolio
refolio setup --sr             # 超解像（Real-ESRGAN、47MB）。300dpi 未満のスキャンに使う
refolio setup --ocr            # 任意: 文字の層（NDLOCR-Lite、約 0.5GB）
refolio doctor                 # 何が入っているか
```

Python 3.10 以上。PDF は pypdfium2 で読むので、poppler や Ghostscript は要りません。`refolio setup --ocr` には
[uv](https://github.com/astral-sh/uv) が要ります（文字認識は専用の環境に入れます）。`--gpu` を付けると NVIDIA の
GPU で読みます（onnxruntime-gpu と CUDA・cuDNN のライブラリ、約 2.4GB）。

## 使い方

```bash
refolio make book.pdf book_refolio.pdf                 # 本全体
refolio make book.pdf out.pdf --size b5                # 用紙の大きさを指定（既定は自動）
refolio make book.pdf out.pdf --binding right          # 右綴じ（縦書き）の本: 右の頁を先に
refolio make book.pdf out.pdf --layout off             # スキャン1枚を1頁のまま、明るさだけ直す
refolio make book.pdf out.pdf --ocr off --sr off       # 文字の層と超解像なしで
refolio text book.pdf --out book.md                   # 文字を Markdown に: 文字層、なければ NDLOCR-Lite、それもなければ手元の AI
```

文字認識と超解像は、入っていれば使います（`--ocr auto`、`--sr auto`）。超解像は 300dpi 未満でスキャンした灰色の
頁にだけかかります。

`refolio text` は読むだけで、PDF は変えません。文字層のない頁は NDLOCR-Lite か、このマシンの画像を読める AI
（設定ファイルの `AI_URL` と `AI_MODEL`。頁を送るのは localhost か `AI_ALLOW` のホストだけ）で読みます。設定ファイルは
どの OS でも `~/.config/refolio/env` で、Priorwork・Octavo と共通です。

どのコマンドも `--json` を付けると、標準出力に JSON Lines（`progress` の行のあと、`result` か `error` が1行）を
出します。`refolio docs` は AI エージェント向けのリファレンスを出すので、Claude Code などのエージェントに
Refolio を動かしてもらえます。

## まだできないこと

- 縦書きの本は `--binding right` を付けてください。まだ自動では判別しません。
- オーバーヘッドスキャナー（ScanSnap SV600）への対応は試験的で、まだ1冊でしか試していません。喉元から 1〜3cm ほどの字は横に縮んだまま残り、いちばん奥の1〜2字で特に目立ちます。
- スキャンやコピーの時点で綴じ目に沈んで写っていない字は戻せません。取るときに喉元を押さえて平らにしてください。

## 謝辞とライセンス

MIT ライセンスです。文字認識は [NDLOCR-Lite](https://github.com/ndl-lab/ndlocr-lite)（国立国会図書館、CC BY 4.0）です。
同梱・取得するソフトウェア: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)
