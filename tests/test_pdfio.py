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


def test_compact_writes_grey_pages_in_four_tones(tmp_path):
    grey, _, _ = _pages()
    w, h, kind, data = book._encode(grey, 80, compact=True)
    assert kind == 4 and len(data) < len(book._encode(grey, 80)[3])
    tones = book.unpack_tones(data, w, h)
    assert set(np.unique(tones)) <= {0, 85, 170, 255}
    assert np.abs(tones.astype(int) - grey).max() <= 43               # the nearest of the four
    f = str(tmp_path / "c.pdf")
    book.write_pdf(f, [(w, h, kind, data, (216.0, 288.0, 0))])
    assert np.array_equal(pdfio.page_image(f, 1, color=False), tones)  # PDFium reads the 2-bit image back


def test_compact_page_is_read_in_full_tones(tmp_path):
    grey, _, _ = _pages()
    r = book._encode(grey, 80, compact="ocr")
    assert r[:4] == book._encode(grey, 80, compact=True)              # the PDF gets the same 4 tones
    book._ocr_image(str(tmp_path / "p"), *r)
    seen = cv2.imread(str(tmp_path / "p.jpg"), cv2.IMREAD_GRAYSCALE)
    assert len(np.unique(seen)) > 4 and np.abs(seen.astype(int) - grey).mean() < 3   # the text layer reads this


def test_compact_keeps_a_smooth_grey_area_as_jpeg():
    g = np.full((800, 600), 255, np.uint8)
    g[100:500, 100:500] = np.linspace(60, 200, 400, dtype=np.uint8)[None, :]   # a photo-like grey ramp
    assert book._encode(g, 80, compact=True)[2] == 2


def test_make_compact(tmp_path):
    src, dst = str(tmp_path / "in.pdf"), str(tmp_path / "out.pdf")
    _write(src)
    assert book.process_pdf(src, dst, workers=1, layout=False, compact=True) == 3
    doc = pdfio.open_pdf(dst)
    filters = [pdfio._images(doc[i])[0].get_filters() for i in range(3)]
    doc.close()
    assert filters == [["FlateDecode"], ["DCTDecode"], ["FlateDecode"]]   # grey in 4 tones, colour JPEG, 1 bit
    assert set(np.unique(pdfio.page_image(dst, 1, color=False))) <= {0, 85, 170, 255}
    assert pdfio.bilevel_pages(dst) == {3}


def test_make_fast(tmp_path):
    # --fast: the same pages (count, size, 1 bit kept), denoised without NLM; the grey page comes out close to the
    # accurate one (only the grain on the paper differs)
    src = str(tmp_path / "in.pdf")
    _write(src)
    out = {}
    for fast in (False, True):
        dst = str(tmp_path / f"out_{fast}.pdf")
        assert book.process_pdf(src, dst, workers=1, layout=False, compact=False, fast=fast) == 3
        assert pdfio.page_info(dst) == pdfio.page_info(src) and pdfio.bilevel_pages(dst) == {3}
        out[fast] = pdfio.page_image(dst, 1, color=False).astype(int)
    assert np.abs(out[True] - out[False]).mean() < 8


def test_gpu_off_without_wgpu(monkeypatch):
    # without wgpu (or a GPU) nothing changes: available() is None and clean runs OpenCV's NLM
    from refolio import gpu, illum
    monkeypatch.setattr(gpu, "_dev", False)
    monkeypatch.setenv("REFOLIO_GPU", "1")
    assert gpu.available() is None and not gpu.enabled()
    g = (np.random.default_rng(0).random((60, 80)) * 255).astype(np.uint8)
    assert np.array_equal(illum._nlm(g, 12, 5, 7), cv2.fastNlMeansDenoising(g, None, h=12, templateWindowSize=5,
                                                                          searchWindowSize=7))
