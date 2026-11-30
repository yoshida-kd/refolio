# Refolio クイックガイド

スキャンした本の PDF から、読みやすい PDF ができるまでの4つの手順です。

## 1. 拡張機能を入れる

VS Code に [Refolio の拡張機能](https://marketplace.visualstudio.com/items?itemName=yoshida-kd.refolio)を入れます。
β版なので、Marketplace では「プレリリース版」として出ています。今のところ Linux（x64）向けです。

## 2. セットアップする

アクティビティバーの **Refolio** を開き、**セットアップ** を押します。必要なものは拡張機能が自動で入れます。
最初に一度だけで、ディスクを約 0.4GB 使います。

## 3. 読みやすい PDF にする

エクスプローラーでスキャンした PDF を右クリックし、**Refolio: 綺麗な PDF にする** を選びます。
コマンドパレットからも選べます。

結果は元の PDF の隣に、名前に `.refolio` を付けて保存されます（`book.pdf` → `book.refolio.pdf`）。
元の PDF は変わりません。600dpi・76頁の本で、約2分かかります。

## 4. 確かめる

終わったら **開く** を押すと、結果がビューアに表示されます。頁の分け目や傾きがおかしい頁がないか、
ざっと確かめてください。気づいたことは [Issue](https://github.com/yoshida-kd/refolio/issues) で知らせてください。

## AI アシスタントに頼む

Claude Code などの AI アシスタントに「この PDF を Refolio で読みやすくして」と頼むこともできます。
Refolio には、アシスタントが読む[リファレンス](../reference/)が付いています。

## 次に読むもの

- [スキャンの取り方](../scanning/): 取り方を少し変えるだけで、結果がかなり良くなります。
- [手引き](../guide/): Refolio がすること、設定、β版でまだできないこと。
