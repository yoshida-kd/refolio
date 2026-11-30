"""PDF in and out without poppler: book.write_pdf writes, pdfio reads back the same pixels."""
import os
import sys
import zlib

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from refolio import book, pdfio  # noqa: E402
from synth import spread  # noqa: E402


def _pages():
    g, _ = spread(shadow=0)
    grey = g[:400, :300]
    colour = cv2.cvtColor(grey, cv2.COLOR_GRAY2BGR)
    colour[50:100, 50:150] = (0, 255, 255)                   # a yellow highlight
    bits = grey >= 128
    return grey, colour, bits


def _write(path):
    grey, colour, bits = _pages()
    jg = cv2.imencode(".jpg", grey, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()
    jc = cv2.imencode(".jpg", colour, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()
    zb = zlib.compress(np.packbits(bits, axis=1).tobytes(), 9)
    pages = [(300, 400, 2, jg, (216.0, 288.0, 0)), (300, 400, 3, jc, (216.0, 288.0, 90)),
             (300, 400, 1, zb, (216.0, 288.0, 0))]
    assert book.write_pdf(path, pages) == 3
    return jg, jc, bits


def test_read_back_as_stored(tmp_path):
    f = str(tmp_path / "t.pdf")
    jg, jc, bits = _write(f)
    assert pdfio.page_count(f) == 3
    info = pdfio.page_info(f)
    assert [round(w) for w, h, r in info] == [216] * 3 and [r for *_, r in info] == [0, 90, 0]
    # JPEG pages: the decoded stored bytes, not a re-rendering
    assert np.array_equal(pdfio.page_image(f, 1, color=False), cv2.imdecode(np.frombuffer(jg, np.uint8), 0))
    assert np.array_equal(pdfio.page_image(f, 2), cv2.imdecode(np.frombuffer(jc, np.uint8), 1))
    # the 1-bit page: same black and white pixels
    b = pdfio.page_image(f, 3, color=False)
    assert np.array_equal(b >= 128, bits)
    assert pdfio.bilevel_pages(f) == {3}


def test_make_keeps_pages_size_and_bits(tmp_path):
    src, dst = str(tmp_path / "in.pdf"), str(tmp_path / "out.pdf")
    _write(src)
    seen = []
    n = book.process_pdf(src, dst, workers=1, progress=lambda d, t, stage: seen.append((d, t)), layout=False)
    assert n == 3 and seen == [(1, 3), (2, 3), (3, 3)]
    assert pdfio.page_info(dst) == pdfio.page_info(src)
    assert pdfio.bilevel_pages(dst) == {3}
    assert pdfio.page_image(dst, 2).shape == (400, 300, 3)  # the colour page stays colour
