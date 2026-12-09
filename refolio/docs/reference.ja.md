# Refolio リファレンス（AI エージェント向け）

Refolio は、製本された本のスキャンを綺麗な PDF にする。字の形は決して変えない。どの処理も、画素を幾何的に動かす（動かし方を記録する）か、なめらかな明るさの倍率を掛けるかのどちらかである。

入っていなければ `pip install refolio` で入れる。VS Code の拡張機能をセットアップした環境なら、VS Code のターミナルでそのまま使える。

コマンドは `--json` を付けて実行し、標準出力の JSON Lines を読む。`progress` の行が 0 行以上続き、最後に `result` か `error` の行がちょうど 1 行出る。終了コードは、成功なら 0、エラーまたは確認の不合格（`guard`・`upscale`）なら 1。

```
{"event": "progress", "done": 3, "total": 61}
{"event": "result", ...}
{"event": "error", "message": "..."}
```

## コマンド

| コマンド | 何をするか | `result` の項目 |
|---|---|---|
| `refolio make 入力.pdf 出力.pdf [--ocr auto\|on\|off] [--sr auto\|on\|off] [--size auto\|a5\|b5\|a4\|...] [--binding left\|right] [--layout on\|off] [--overhead auto\|on\|off] [--quality 80] [--compact on\|off] [--fast on\|off] [--gpu auto\|on\|off] [--workers N]` | スキャンした本を見やすくする。見開き（横長のスキャン。`--split auto\|on\|off`）は喉元で頁に分ける。頁ごとに傾きを直し、紙の外を切り落とし（スキャナーの地の黒も消す）、本全体で一つの定型の用紙に、文字の塊がどの頁でも同じ位置に来るように置く（`--size auto` は頁が等倍で収まる一番小さい定型。大きさを指定すると、それに合わせて拡大・縮小する）。出力の解像度は最大 400dpi（`--dpi`）。喉元近くの反りは、目に見えるほどなら直す（`--dewarp auto\|on\|off`）。`--binding right` は見開きの右の頁を先にする（縦書きの本）。上からスキャンした見開き（SV600 など。黒い地の上の本。`--overhead auto` で見分ける。`on`・`off` も指定できる）は、頁の縁に沿って切り出し、頁ごとに上下の縁の間でまっすぐにし、`--size auto` では頁にいちばん近い A 判（A6〜A3）に置く（本は台より高い所で持たれていて、大きさはおおよそしかわからない。A 判と B 判は形が同じなので見分けられず、B6 の本は A5 になる。本の大きさにするなら `--size b6` などを指定する）。本を押さえる手は白にする。手が印刷に掛かっている頁はスキャンのまま残して知らせる。そのうえで綴じ目の影を消し、紙を白にし、ざらつきを均す。文字認識が入っていれば、透明な文字の層（検索・コピー用）も載せる（`--ocr auto`）。色のある頁は色のまま、1 ビットの頁は 1 ビットのまま。`--compact on`（既定）は PDF を小さくする（およそ3分の1）。灰色の頁を JPEG ではなく4段の濃さで書く（写真のようななめらかな灰色のある頁は JPEG のまま）。`--compact off` は灰色の頁を JPEG で書く。`--fast on` は速さを優先する（2倍近く速い）。ざらつきを時間のかかるノイズ除去ではなく軽いぼかしで均すので、紙にざらつきが少し残る。字の形は同じ（`off` が既定で、精度を優先）。`--gpu auto`（既定）は、GPU があればざらつきを GPU で均す（Vulkan・Metal・DX12。`pip install refolio[gpu]` で入れる）。見た目は CPU と同じ（画素の差は最大 1 階調）で、何倍も速い。`on` は GPU がなければ誤りで止まる。`off` は CPU のまま。`--layout off` はスキャン 1 枚を 1 頁のまま、大きさも解像度も変えず、明るさだけを直す。超解像（`--sr auto` が既定でエンジンが入っていれば使う。`on`・`off` も指定できる）は、300dpi 未満（`--sr-below`）でスキャンした灰色の頁を GPU で 400dpi（`--sr-target`）に超解像する。先に影を均してからかけ、綴じ目の影が深い所はスキャンのまま残す（そこでは超解像の後に字が読み違えられた）。字形の番人を通った頁だけ使う。`progress` の行には `stage`（`sr`、`analyse`、`pages`、`ocr` の順）が付く。 | `src`, `dst`, `pages`, `seconds`, `ocr`, `sr`（`null`、または `accepted`, `rejected`, `skipped`, `error`, `rejected_pages`）, `gpu`（GPU の名前。CPU なら `null`）, `layout`（`--layout off` なら `null`。ほかは `size`, `mm`, `dpi`, `scale`, `spreads`, `dewarped`, `split_check`: 分割位置が前後と揃っていないスキャン。確かめる価値がある。`overhead`: 上からスキャンした見開きの数。`hand_check`: 手が印刷に掛かっている頁） |
| `refolio layout 画像かフォルダ... --out フォルダ [--map CSV] [--size auto\|b5\|...] [--dpi 400] [--src-dpi N] [--deskew on\|off] [--binding left\|right] [--plain フォルダ] [--dewarp auto\|on\|off] [--gpu auto\|on\|off] [--compact on\|off]` | 分け終えた頁の画像（名前に `_L` / `_R`: 左／右の頁。無ければ1頁）を、`make` と同じく傾きを直し、切り出し、きれいにして（反りの補正と分割はしない）、本で1つの用紙サイズに置く。頁ごとに同じ名前の JPEG を `--out` に書く。頁の印刷はすべて用紙に収める（頁をずらすか、その頁だけ縮める）。`--map`: 頁ごとのアフィン写像（スキャンの画素→出力の画素: x' = a·x + b·y + c、y' = d·x + e·y + f）の CSV（列 `name`, `src_w`, `src_h`, `out_w`, `out_h`, `a`..`f`, `angle` ほか）。`--plain フォルダ`: 同じ頁をスキャンのまま（切り出し・傾き直し・配置だけ）同じ位置に書く。写像は1つで両方に効く。画像が解像度を持たないときは `--src-dpi`。`--dewarp auto`（既定は `off`）: 喉元の反りが見える頁では反りを直す（縮んだ字を横に戻し、曲がった行をまっすぐにする）。その頁の写像はアフィンではない: 行の `grid` が写像の隣の `grid/<名前>.json` を指す。中身は `step`・`nx`・`ny` と `x`・`y`（[行][列]）: スキャンの `step` 画素ごとの点の出力での位置で、間は双線形。`a`..`f` はいちばん近いアフィンにすぎない。`--gpu` は `make --gpu` と同じ。`--compact on`（既定は `off`）: 灰色の頁を4階調の PNG（2 bit、同じ名前で拡張子 `.png`）で書く。JPEG のおよそ4分の1の大きさ。写真のある頁と `--plain` の頁は JPEG のまま。写像と格子は変わらない。 | `out`, `map`, `pages`, `gpu`, `size`, `mm`, `dpi`, `scale` |
| `refolio text 入力.pdf [--out 出力.md] [--engine auto\|layer\|ndlocr\|ai] [--pages 1-5,8] [--clean] [--ocr-device auto\|cpu\|cuda] [--ai-url URL] [--ai-model 名前] [--ai-allow ホスト,...]` | PDF の文字を Markdown にする。頁ごとに `=== page N ===` の印を付ける（N は PDF の頁番号）。読むだけで PDF は変えない。`--engine auto` は頁ごとに選ぶ: その頁に文字層があれば（20 字以上）それを使い、なければ NDLOCR-Lite（入っていれば。`refolio setup --ocr`）、それもなければこのマシンの AI（OpenAI 互換の `/chat/completions`。頁を 150dpi の PNG で送る）。`layer` と `ndlocr` はどこにも送らない。`ai` が送るのは localhost、ループバックのアドレス、`--ai-allow`（なければ `AI_ALLOW`）のホストだけ。ほかのホストは送る前に断る。鍵は送らない。`--ai-url` / `--ai-model` は設定ファイルの `AI_URL` / `AI_MODEL` に代わる（そのときはどちらもファイルから読まない）。`--clean`: 読む前に傾きを直し、綴じ目の影を消す（既定は使わない。読みへの効果はまだ測っていない）。`--out` がなければ Markdown を標準出力に出す（`--json` のときは result の `text` に入れる）。`progress` の行には `stage`（`pages`、`ndlocr`、`ai`）が付く。 | `src`, `pages`, `engines`（文字列の頁番号 → `layer`・`ndlocr`・`ai`）, `out`（`--out` がなければ `null`）, `text`（`--out` がないときだけ） |
| `refolio setup [--ocr [--gpu]] [--sr]` | `--ocr` は文字認識（NDLOCR-Lite。専用の環境に uv で入れる）とそのモデル（約 151MB）、`--gpu` は onnxruntime-gpu（NVIDIA）。`--sr` は超解像のエンジン（Real-ESRGAN。47MB を取ってきて SHA-256 で確かめる）。 | `ocr`, `sr`（エンジンのパス） |
| `refolio doctor [--gpu]` | 何が入っているか。`--gpu` は超解像のエンジンを小さな画像で一度動かす（GPU を使う。数秒かかる）。 | `version`, `python`, `platform`, `home`, `packages`, `ocr`（`engine`, `gpu_runtime`）, `sr`（`engine`。`--gpu` のときは `ok`, `gpus`, `error` も）, `config`（`path`, `exists`, `sources`: 設定 → `env` か `file`） |
| `refolio docs [--lang en\|ja]` | この文書。 | `text` |
| `refolio spreads 本.pdf` | 見開きごとの分け目と、冊の中で分け目が跳ねた見開き（`outlier`）。 | `rows` |
| `refolio pages 頁.jpg...` | 分けた頁の欠陥の物差し: `edge_cut`, `shadow_depth`, `shadow_width`, `curvature`。 | `rows` |
| `refolio guard 元画像 処理後の画像` | 同じ幾何の2枚の画像を字ごとに比べる。1字でも変わっていれば終了コード 1。 | `glyphs`, `worst_iou`, `n_failed`, `failed` |
| `refolio upscale 頁 --out ファイル [--scale 4]` | 超解像（Real-ESRGAN、GPU で動く）。`guard` を通ったときだけ書く。通らなければ確かめ用に `ファイル.rejected.*` を書き、終了コード 1。 | `accepted`, `out`, `rejected`, `glyphs`, `n_failed` |

ほかに `split`・`process`・`view`・`inbox`（一段だけの道具と、フォルダの見張り）がある。`refolio --help` を参照。

## 設定

設定ファイルはマシンに1つで、Priorwork・Octavo と共通: どの OS でも `~/.config/refolio/env`（Windows は
`%USERPROFILE%\.config\refolio\env`。Linux で `XDG_CONFIG_HOME` があれば `$XDG_CONFIG_HOME/refolio/env`。
`REFOLIO_CONFIG` で別のファイルを指せる）。`KEY=value` の行、`#` で始まるコメントの行。値は引用符で囲んでもよい。
知らないキーは無視する。権限は 600 にする（緩ければ警告する）。Refolio が読むのは `REFOLIO_HOME`・`REFOLIO_ESRGAN`・
`REFOLIO_NDLOCR`・`REFOLIO_UV`・`REFOLIO_LANG`、それに `text --engine ai` 用の `AI_URL`・`AI_MODEL`・`AI_TIMEOUT`（秒）・
`AI_ALLOW`（このマシンとみなすホスト。カンマ区切り）。Refolio の名前の環境変数（`REFOLIO_HOME`、`REFOLIO_AI_URL` など）は
ファイルより優先する。接頭辞のない `AI_URL` などの環境変数は読まない。AI の鍵は読まない。`doctor` がそれぞれの設定の出どころを示す。

## 人のために使うときの注意

- 出力は入力の隣に別の名前で書く（`book.pdf` → `book_refolio.pdf`）。スキャンを上書きしない。
- `make` は 61 頁・130MB の本で、CPU で約 70 秒かかった（文字の層なし）。文字の層を付けると時間はおよそ倍になる（600dpi の本の 4 頁で、なし 10 秒・あり 21 秒）。進み具合は `progress` の行から示す。
- 超解像で文字認識が良くなると約束しない。見やすさのために既定でオン（入っていれば）だが、読みの精度への効果はまだ示されていない。
- 数字は Refolio が出したものを伝え、目分量で見積もらない。
