"""Japanese for what the CLI prints. Keys are the English passed to i18n.t(), exactly. Keep the slot names; English
plurals ({n|# page|# pages}) become {n}. tests/test_i18n.py checks this table against the code."""

MESSAGES = {
    "error: {message}": "エラー: {message}",
    "no such file: {path}": "ファイルがありません: {path}",
    "cannot read the image {path}": "画像を読めません: {path}",
    "{path} does not say its resolution (give --src-dpi)": "{path} に解像度が書かれていません（--src-dpi で指定してください）",
    "Wrote {path} ({n|# page|# pages})": "{path} を書きました（{n} 頁）",
    "{name}: {n|# page|# pages}, {s} s": "{name}: {n} 頁、{s} 秒",
    "{name}: failed: {error}": "{name}: 失敗 {error}",
    "Not used: the shape changed in {bad} of {n} glyphs (worst agreement {worst}): {where}":
        "使いません: {n} 字のうち {bad} 字で形が変わりました（最悪の一致 {worst}）: {where}",
    "Wrote {path} ({n} glyphs, worst agreement {worst})": "{path} を書きました（{n} 字、最悪の一致 {worst}）",
    "Real-ESRGAN is not installed: put realesrgan-ncnn-vulkan in {dir}, or set REFOLIO_ESRGAN":
        "Real-ESRGAN が入っていません: realesrgan-ncnn-vulkan を {dir} に置くか、REFOLIO_ESRGAN で場所を指定してください",
    "text recognition: {path}": "文字認識: {path}",
    "text recognition: not installed (refolio setup --ocr)": "文字認識: 入っていません（refolio setup --ocr）",
    "text recognition is not installed (run `refolio setup --ocr`)": "文字認識が入っていません（`refolio setup --ocr` を実行してください）",
    "text recognition failed: {error}": "文字認識が失敗しました: {error}",
    "the GPU run failed; reading on the CPU": "GPU での読み取りが失敗したので、CPU で読みます",
    "uv is needed to install the text recognition (set REFOLIO_UV, or put uv on PATH)":
        "文字認識を入れるには uv が要ります（REFOLIO_UV で場所を指定するか、uv を PATH に置いてください）",
    "Downloading the text recognition models (first run)": "文字認識のモデルを取ってきています（初回だけ）",
    "nothing to set up: give --ocr and/or --sr": "準備するものがありません: --ocr か --sr（両方でも）を付けてください",
    "the super-resolution engine is not installed (run `refolio setup --sr`)": "超解像のエンジンが入っていません（`refolio setup --sr` を実行してください）",
    "super-resolution: {a} pages used, {r} rejected by the glyph guard, {s} left as scanned": "超解像: {a} 頁で使い、{r} 頁は字形の番人が落とし、{s} 頁はスキャンのまま",
    "super-resolution stopped: {error}": "超解像を途中でやめました: {error}",
    "{s|# spread|# spreads} split; paper {size} ({w} x {h} mm), {dpi} dpi": "見開き {s} を分割。用紙 {size}（{w} x {h} mm）、{dpi} dpi",
    "page curl flattened on {n|# page|# pages}": "{n} 頁で反りを直しました",
    "check the split of scans {pages}: out of line with their neighbours": "スキャン {pages} の分割位置は前後と揃っていません。確かめてください",
    "Downloading the super-resolution engine: {url}": "超解像のエンジンを取ってきています: {url}",
    "the download does not match its checksum ({got}); nothing was installed": "取ってきたものが確かめの値と合いません（{got}）。何も入れていません",
    "the download does not hold {name}": "取ってきたものに {name} がありません",
    "Set up: {what}": "準備しました: {what}",
    "data folder: {path}": "データの置き場所: {path}",
    "super-resolution engine: {path}": "超解像のエンジン: {path}",
    "super-resolution engine: not installed": "超解像のエンジン: 入っていません",
    "GPU: works ({names})": "GPU: 使えます（{names}）",
    "GPU: does not work ({error})": "GPU: 使えません（{error}）",
}
