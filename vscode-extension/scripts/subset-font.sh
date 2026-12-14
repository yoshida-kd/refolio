#!/bin/sh
# How media/fonts/NotoSansJP-Regular.otf was made (2026-12-14; not run by the build). Noto Sans CJK JP Regular 2.004
# (OFL-1.1, no reserved font name) cut to the characters of CP932 (JIS X 0208, NEC and IBM extensions), Latin-1,
# general punctuation and the CJK / full-width blocks, with the vertical forms (vert, vrt2, vkna) and no hinting:
# 1.7 MB instead of 19 MB. PDFium in the webview uses it for Japanese fonts a PDF does not embed (it sees no system fonts).
set -e
src=${1:-/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc}
python3 - <<'PY' > /tmp/jp_chars.txt
cs = set(range(0x20, 0x7f)) | set(range(0xa0, 0x180)) | set(range(0x2000, 0x2070)) | set(range(0x3000, 0x3100)) | set(range(0xff00, 0xfff0))
for hi in range(0x81, 0xff):
    for lo in range(0x40, 0xfd):
        try: cs.update(ord(c) for c in bytes([hi, lo]).decode('cp932'))
        except UnicodeDecodeError: pass
for b in range(0x20, 0xe0):
    try: cs.update(ord(c) for c in bytes([b]).decode('cp932'))
    except UnicodeDecodeError: pass
print(','.join('U+%04X' % c for c in sorted(cs)))
PY
uvx --from fonttools pyftsubset "$src" --font-number=0 --unicodes-file=/tmp/jp_chars.txt \
  --layout-features='vert,vrt2,vkna' --no-hinting --name-IDs='*' --output-file="$(dirname "$0")/../media/fonts/NotoSansJP-Regular.otf"
