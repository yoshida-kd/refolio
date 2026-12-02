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
| `refolio make 入力.pdf 出力.pdf [--ocr auto\|on\|off] [--sr auto\|on\|off] [--size auto\|a5\|b5\|a4\|...] [--binding left\|right] [--layout on\|off] [--quality 80] [--workers N]` | スキャンした本を見やすくする。見開き（横長のスキャン。`--split auto\|on\|off`）は喉元で頁に分ける。頁ごとに傾きを直し、紙の外を切り落とし（スキャナーの地の黒も消す）、本全体で一つの定型の用紙に、文字の塊がどの頁でも同じ位置に来るように置く（`--size auto` は頁が等倍で収まる一番小さい定型。大きさを指定すると、それに合わせて拡大・縮小する）。出力の解像度は最大 400dpi（`--dpi`）。喉元近くの反りは、目に見えるほどなら直す（`--dewarp auto\|on\|off`）。`--binding right` は見開きの右の頁を先にする（縦書きの本）。そのうえで綴じ目の影を消し、紙を白にし、ざらつきを均す。文字認識が入っていれば、透明な文字の層（検索・コピー用）も載せる（`--ocr auto`）。色のある頁は色のまま、1 ビットの頁は 1 ビットのまま。`--layout off` はスキャン 1 枚を 1 頁のまま、大きさも解像度も変えず、明るさだけを直す。超解像（`--sr auto` が既定でエンジンが入っていれば使う。`on`・`off` も指定できる）は、300dpi 未満（`--sr-below`）でスキャンした灰色の頁を GPU で 400dpi（`--sr-target`）に超解像する。字形の番人を通った頁だけ使う。`progress` の行には `stage`（`sr`、`analyse`、`pages`、`ocr` の順）が付く。 | `src`, `dst`, `pages`, `seconds`, `ocr`, `sr`（`null`、または `accepted`, `rejected`, `skipped`, `error`, `rejected_pages`）, `layout`（`--layout off` なら `null`。ほかは `size`, `mm`, `dpi`, `scale`, `spreads`, `dewarped`, `split_check`: 分割位置が前後と揃っていないスキャン。確かめる価値がある） |
| `refolio layout 画像かフォルダ... --out フォルダ [--map CSV] [--size auto\|b5\|...] [--dpi 400] [--src-dpi N] [--deskew on\|off] [--binding left\|right] [--plain フォルダ]` | 分け終えた頁の画像（名前に `_L` / `_R`: 左／右の頁。無ければ1頁）を、`make` と同じく傾きを直し、切り出し、きれいにして（反りの補正と分割はしない）、本で1つの用紙サイズに置く。頁ごとに同じ名前の JPEG を `--out` に書く。頁の印刷はすべて用紙に収める（頁をずらすか、その頁だけ縮める）。`--map`: 頁ごとのアフィン写像（スキャンの画素→出力の画素: x' = a·x + b·y + c、y' = d·x + e·y + f）の CSV（列 `name`, `src_w`, `src_h`, `out_w`, `out_h`, `a`..`f`, `angle` ほか）。`--plain フォルダ`: 同じ頁をスキャンのまま（切り出し・傾き直し・配置だけ）同じ位置に書く。写像は1つで両方に効く。画像が解像度を持たないときは `--src-dpi`。`--dewarp auto`（既定は `off`）: 喉元の反りで縮んだ字を、反りが見える頁で横に戻す（行は動かさない）。その頁の写像はアフィンではない: 行の `grid` が写像の隣の `grid/<名前>.json` を指す。中身は `step`・`nx`・`ny` と `x`・`y`（[行][列]）: スキャンの `step` 画素ごとの点の出力での位置で、間は双線形。`a`..`f` はいちばん近いアフィンにすぎない。 | `out`, `map`, `pages`, `size`, `mm`, `dpi`, `scale` |
| `refolio setup [--ocr [--gpu]] [--sr]` | `--ocr` は文字認識（NDLOCR-Lite。専用の環境に uv で入れる）とそのモデル（約 151MB）、`--gpu` は onnxruntime-gpu（NVIDIA）。`--sr` は超解像のエンジン（Real-ESRGAN。47MB を取ってきて SHA-256 で確かめる）。 | `ocr`, `sr`（エンジンのパス） |
| `refolio doctor [--gpu]` | 何が入っているか。`--gpu` は超解像のエンジンを小さな画像で一度動かす（GPU を使う。数秒かかる）。 | `version`, `python`, `platform`, `home`, `packages`, `ocr`（`engine`, `gpu_runtime`）, `sr`（`engine`。`--gpu` のときは `ok`, `gpus`, `error` も） |
| `refolio docs [--lang en\|ja]` | この文書。 | `text` |
| `refolio spreads 本.pdf` | 見開きごとの分け目と、冊の中で分け目が跳ねた見開き（`outlier`）。 | `rows` |
| `refolio pages 頁.jpg...` | 分けた頁の欠陥の物差し: `edge_cut`, `shadow_depth`, `shadow_width`, `curvature`。 | `rows` |
| `refolio guard 元画像 処理後の画像` | 同じ幾何の2枚の画像を字ごとに比べる。1字でも変わっていれば終了コード 1。 | `glyphs`, `worst_iou`, `n_failed`, `failed` |
| `refolio upscale 頁 --out ファイル [--scale 4]` | 超解像（Real-ESRGAN、GPU で動く）。`guard` を通ったときだけ書く。通らなければ確かめ用に `ファイル.rejected.*` を書き、終了コード 1。 | `accepted`, `out`, `rejected`, `glyphs`, `n_failed` |

ほかに `split`・`process`・`view`・`inbox`（一段だけの道具と、フォルダの見張り）がある。`refolio --help` を参照。

## 人のために使うときの注意

- 出力は入力の隣に別の名前で書く（`book.pdf` → `book_refolio.pdf`）。スキャンを上書きしない。
- `make` は 61 頁・130MB の本で、CPU で約 70 秒かかった（文字の層なし）。文字の層を付けると時間はおよそ倍になる（600dpi の本の 4 頁で、なし 10 秒・あり 21 秒）。進み具合は `progress` の行から示す。
- 超解像で文字認識が良くなると約束しない。見やすさのために既定でオン（入っていれば）だが、読みの精度への効果はまだ示されていない。
- 数字は Refolio が出したものを伝え、目分量で見積もらない。
