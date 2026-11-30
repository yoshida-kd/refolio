#!/bin/sh
# クイックガイド・手引き・スキャンの取り方（site/*.md）とリファレンス（refolio/docs/reference.*.md。`refolio docs` と同じ文章）を、
# Pages に出す HTML にする（Octavo の site/build.sh と同じ作り）。
#   sh site/build.sh <出力先>   ->  <出力先>/{quickstart,guide,scanning,reference}/index.html と ja/ の下の同じもの
# .github/workflows/pages.yml とテストが使う。
#
# 見出しの id は GitHub と同じ作り方（gfm_auto_identifiers）。日本語の行の途中の改行は空白にしない
# （east_asian_line_breaks）。
set -eu
out=${1:?usage: sh site/build.sh <output dir>}
here=$(cd "$(dirname "$0")" && pwd)
repo=$(dirname "$here")

if pandoc --help | grep -q -- '--syntax-highlighting'; then
  nohl=--syntax-highlighting=none
else
  nohl=--no-highlight
fi

page() {  # page <原稿> <出力> <言語> <題> <説明> <目次の見出し> <根> <トップ> <フォルダー名>
  mkdir -p "$(dirname "$2")"
  pandoc "$1" -f markdown+gfm_auto_identifiers+east_asian_line_breaks -t html5 \
    --template "$here/guide.html" --toc --toc-depth=3 --wrap=none "$nohl" \
    -V lang="$3" -V "$3=1" -M pagetitle="$4" -V description="$5" -V toclabel="$6" \
    -V root="$7" -V home="$8" -V slug="$9" -V "nav_$9=1" -o "$2"
}

page "$here/quickstart.md" "$out/quickstart/index.html" en "Refolio quick guide" \
  "From installing Refolio to your first readable PDF in four steps: install the extension, set up, make the PDF, check it." \
  "Contents" "../" "../" quickstart
page "$here/quickstart.ja.md" "$out/ja/quickstart/index.html" ja "Refolio クイックガイド" \
  "Refolio を入れてから、最初の読みやすい PDF ができるまでの4つの手順。拡張機能を入れる、セットアップする、PDF を作る、確かめる。" \
  "目次" "../../" "../" quickstart
page "$here/scanning.md" "$out/scanning/index.html" en "Scanning tips" \
  "How to scan or copy a bound book for the best result with Refolio: press the gutter flat, thick books page by page, lighter copies." \
  "Contents" "../" "../" scanning
page "$here/scanning.ja.md" "$out/ja/scanning/index.html" ja "スキャンの取り方" \
  "Refolio でよい結果を得るための、製本された本のスキャン・コピーの取り方。喉元を押さえる、厚い本は1頁ずつ、濃度は薄めに。" \
  "目次" "../../" "../" scanning
page "$here/guide.md" "$out/guide/index.html" en "Refolio guide" \
  "How to use Refolio: making a readable PDF from a scanned book, what each step does, the settings, and what the beta cannot do yet." \
  "Contents" "../" "../" guide
page "$here/guide.ja.md" "$out/ja/guide/index.html" ja "Refolio 手引き" \
  "Refolio の使い方。スキャンした本から読みやすい PDF を作る手順、各段のすること、設定、β版でまだできないこと。" \
  "目次" "../../" "../" guide
page "$repo/refolio/docs/reference.en.md" "$out/reference/index.html" en "Refolio reference" \
  "Every Refolio command and its JSON output, written for AI assistants. The same text comes with Refolio: refolio docs." \
  "Contents" "../" "../" reference
page "$repo/refolio/docs/reference.ja.md" "$out/ja/reference/index.html" ja "Refolio リファレンス" \
  "Refolio のコマンドと JSON の出力のすべて。AI アシスタント向け。同じ文章が Refolio に同梱されている（refolio docs）。" \
  "目次" "../../" "../" reference
