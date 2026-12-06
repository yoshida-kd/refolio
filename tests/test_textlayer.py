"""The invisible text layer: the text reads back (search and copy), at the place of its box, and draws nothing."""
import os
import sys

import cv2
import numpy as np
import pypdfium2 as pdfium

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from refolio import book, ocr, pdfio, textlayer  # noqa: E402

W, H, PW, PH = 1000, 1400, 500.0, 700.0                     # image px, page pt (0.5 pt per px)
LINES = [dict(box=(100, 100, 700, 160), text="国立国会図書館 調査局", vertical=False),
         dict(box=(800, 300, 860, 1000), text="縦書きの行𠮷", vertical=True),
         dict(box=(100, 1200, 400, 1240), text="Mine Bureau", vertical=False)]


def _pdf(path, lines=LINES, rot=0):
    img = np.full((H, W), 255, np.uint8)
    jpg = cv2.imencode(".jpg", img)[1].tobytes()
    book.write_pdf(path, [(W, H, 2, jpg, (PW, PH, rot), lines)], text=True)


def test_text_reads_back_and_sits_in_its_box(tmp_path):
    f = str(tmp_path / "t.pdf")
    _pdf(f)
    doc = pdfium.PdfDocument(f)
    tp = doc[0].get_textpage()
    text = tp.get_text_range()
    for ln in LINES:
        assert ln["text"].replace(" ", "") in text.replace(" ", "").replace("\r", "").replace("\n", ""), text
    # every character's box lies inside its line's box (in pt), within 1 pt
    chars = []                                              # (char, box) in pdfium's order, generated spaces skipped
    i = 0
    while i < tp.count_chars():
        c, step = tp.get_text_range(i, 1), 1
        if not c or 0xD800 <= ord(c[0]) <= 0xDFFF:           # a character outside the BMP is two UTF-16 units
            c, step = tp.get_text_range(i, 2), 2
        if c.strip():
            chars.append((c, tp.get_charbox(i)))
        i += step
    want = [(ch, ln) for ln in LINES for ch in ln["text"].replace(" ", "")]
    assert [c for c, _ in chars] == [ch for ch, _ in want]
    for (c, (l, b, r, t)), (_, ln) in zip(chars, want):
        x0, y0, x1, y1 = ln["box"]
        bx0, bx1 = x0 * PW / W, x1 * PW / W
        by0, by1 = PH - y1 * PH / H, PH - y0 * PH / H
        assert bx0 - 1 <= l and r <= bx1 + 1 and by0 - 1 <= b and t <= by1 + 1, (c, (l, b, r, t), (bx0, by0, bx1, by1))


def test_nothing_is_drawn(tmp_path):
    f = str(tmp_path / "t.pdf")
    _pdf(f)
    a = pdfium.PdfDocument(f)[0].render(scale=1).to_numpy()
    assert a.min() >= 250                                    # a white page stays white


def test_rotated_page_and_no_lines(tmp_path):
    f = str(tmp_path / "t.pdf")
    _pdf(f, lines=[], rot=90)
    assert pdfio.page_info(f) == [(PW, PH, 90)]
    assert pdfium.PdfDocument(f)[0].get_textpage().get_text_range() == ""


def test_font_is_well_formed():
    import struct
    f = textlayer.glyphless_font()
    n = struct.unpack(">H", f[4:6])[0]
    tags = [f[12 + 16 * i:16 + 16 * i] for i in range(n)]
    assert tags == sorted(tags) and b"glyf" in tags and b"cmap" in tags
    total = sum(struct.unpack(">%dI" % (len(f) // 4), f + b"\0" * (-len(f) % 4))) & 0xFFFFFFFF
    assert total == 0xB1B0AFBA                               # checkSumAdjustment makes the whole font sum to this


def test_parse_ndlocr_json(tmp_path):
    import json
    p = tmp_path / "p1.json"
    p.write_text(json.dumps({"contents": [[
        {"boundingBox": [[10, 20], [10, 40], [110, 20], [110, 40]], "text": "鉱山局", "isVertical": "false", "confidence": .9},
        {"boundingBox": [[200, 20], [200, 300], [230, 20], [230, 300]], "text": "縦", "isVertical": "true", "confidence": .8},
        {"boundingBox": [[10, 20], [10, 40], [110, 20], [110, 40]], "text": "鉱山局", "isVertical": "false", "confidence": .9},
        {"boundingBox": [[300, 20], [300, 40], [400, 20], [400, 40]], "text": "鉱山局", "isVertical": "false", "confidence": .9},
        {"boundingBox": [], "text": "x", "isVertical": "false"}]], "imginfo": {}}), encoding="utf-8")
    assert ocr.parse(str(p)) == [
        dict(box=(10, 20, 110, 40), text="鉱山局", vertical=False, confidence=.9),
        dict(box=(200, 20, 230, 300), text="縦", vertical=True, confidence=.8),
        dict(box=(300, 20, 400, 40), text="鉱山局", vertical=False, confidence=.9)]   # the same line twice: once
