# Refolio

**Turn scans of bound books into clean, searchable PDFs — without changing a glyph.**

[日本語](README.ja.md) · Guide: [yoshida-kd.github.io/refolio](https://yoshida-kd.github.io/refolio/)

Refolio takes a PDF of a scanned or photocopied book — open as spreads, or page by page — and makes one that is
easier to read: spreads split at the gutter, pages straightened and trimmed, page curl near the spine flattened,
one standard paper size for the whole book with the text block at the same place on every page, the binding
shadow and paper grain removed, and, optionally, an invisible text layer for search and copy.

It is a command-line tool (`refolio`) and a [VS Code extension](vscode-extension/README.md). Everything runs on
your machine.

## Principle

Refolio never draws a glyph. Every step either moves pixels geometrically (split, rotate, trim, flatten the curl,
place on the paper; each step is recorded, so coordinates can be carried between the scan and the result) or
multiplies them by a smooth brightness gain. Super-resolution is the only step that makes new pixels, and a
super-resolved page is used only if every glyph keeps its shape (`glyph_guard`).

## Install

```bash
pip install refolio            # or: uv tool install refolio
refolio setup --sr             # super-resolution (Real-ESRGAN, 47 MB), used for scans below 300 dpi
refolio setup --ocr            # optional: the text layer (NDLOCR-Lite, about 0.5 GB)
refolio doctor                 # what is installed
```

Python 3.10 or later. PDFs are read with pypdfium2, so nothing else (poppler, Ghostscript) is needed.
`refolio setup --ocr` needs [uv](https://github.com/astral-sh/uv): the text recognition lives in its own
environment. Add `--gpu` to read on an NVIDIA GPU (onnxruntime-gpu with the CUDA and cuDNN libraries, about 2.4 GB).

## Use

```bash
refolio make book.pdf book_refolio.pdf                 # the whole book
refolio make book.pdf out.pdf --size b5                # another paper size (auto by default)
refolio make book.pdf out.pdf --binding right          # right-bound books (vertical text): right page first
refolio make book.pdf out.pdf --layout off             # keep every scan as one page; only the brightness changes
refolio make book.pdf out.pdf --ocr off --sr off       # without the text layer or super-resolution
refolio layout pages/ --out clean/ --src-dpi 400      # page images already split (_L / _R): one paper size, map.csv
refolio text book.pdf --out book.md                   # the text as Markdown: text layer, else NDLOCR-Lite, else a local AI
```

Text recognition and super-resolution are used when they are installed (`--ocr auto`, `--sr auto`).
Super-resolution touches only grey pages scanned below 300 dpi.

`refolio text` only reads (the PDF is not changed). Pages without a text layer are read by NDLOCR-Lite, or by a
vision model on this machine (`AI_URL` and `AI_MODEL` in the settings file; pages go only to localhost or a host in
`AI_ALLOW`). The settings file is `~/.config/refolio/env` on every OS, shared with Priorwork and Octavo.

Every command takes `--json` and then prints JSON Lines on stdout: `progress` lines, then one `result` or `error`.
`refolio docs` prints a reference written for AI agents (Claude Code and others), so an agent can run Refolio for
you.

## Not yet supported

- Vertical text: give `--binding right`; it is not detected yet.
- Overhead scanners (ScanSnap SV600), experimental: tried on one book so far. Within about 1-3 cm of the spine the
  print stays narrower than the rest, most of all the last glyph or two.
- Text that was hidden in the fold when the book was scanned or copied cannot be recovered: press the book flat at
  the spine.

## Credits and licenses

MIT License.
Text recognition: [NDLOCR-Lite](https://github.com/ndl-lab/ndlocr-lite) (National Diet Library, Japan; CC BY 4.0).
Third-party software: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
