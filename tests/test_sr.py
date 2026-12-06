"""Super-resolution inside make, with stand-in engines (no GPU): a page is used only when the glyph guard passes,
and only grey pages below --sr-below dpi are tried."""
import os
import stat
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from refolio import book, pdfio, sr  # noqa: E402
from test_pdfio import _write  # noqa: E402

ENGINE = """#!{python}
import sys, cv2
a = sys.argv
i, o, s = a[a.index("-i") + 1], a[a.index("-o") + 1], int(a[a.index("-s") + 1])
g = cv2.imread(i, cv2.IMREAD_GRAYSCALE)
u = cv2.resize(g, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)
{change}
cv2.imwrite(o, u)
"""


def _engine(tmp_path, name, change=""):
    if os.name == "nt":
        pytest.skip("stand-in engine is a script")
    f = tmp_path / name
    f.write_text(ENGINE.format(python=sys.executable, change=change))
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    return str(f)


def _make(tmp_path, monkeypatch, engine, **kw):
    monkeypatch.setenv("REFOLIO_ESRGAN", engine)
    src, dst = str(tmp_path / "in.pdf"), str(tmp_path / "out.pdf")
    _write(src)                                            # 100 dpi: grey, colour, 1-bit
    stats = {}
    seen = []
    book.process_pdf(src, dst, workers=1, sr=True, stats=stats, progress=lambda d, t, s: seen.append(s), layout=False, **kw)
    return dst, stats["sr"], seen


def test_a_faithful_upscale_is_used(tmp_path, monkeypatch):
    dst, st, seen = _make(tmp_path, monkeypatch, _engine(tmp_path, "good"))
    assert (st["accepted"], st["rejected"], st["skipped"], st["error"]) == (1, 0, 2, None)
    assert pdfio.page_image(dst, 1, color=False).shape == (1600, 1200)   # 100 dpi x4 = 400 dpi
    assert pdfio.page_image(dst, 2).shape == (400, 300, 3)              # colour page: as scanned
    assert pdfio.bilevel_pages(dst) == {3}                               # 1-bit page: as scanned
    assert pdfio.page_info(dst) == pdfio.page_info(str(tmp_path / "in.pdf"))
    assert seen[0] == "sr" and "pages" in seen


def test_a_changed_glyph_keeps_the_scan(tmp_path, monkeypatch):
    dst, st, _ = _make(tmp_path, monkeypatch, _engine(tmp_path, "bad", "u[: u.shape[0] // 2, :] = 255"))
    assert (st["accepted"], st["rejected"], st["rejected_pages"]) == (0, 1, [1])
    assert pdfio.page_image(dst, 1, color=False).shape == (400, 300)


def test_high_resolution_pages_are_not_tried(tmp_path, monkeypatch):
    _, st, _ = _make(tmp_path, monkeypatch, _engine(tmp_path, "good"), sr_below=100)
    assert (st["accepted"], st["skipped"]) == (0, 3)


def test_a_failing_engine_leaves_the_rest(tmp_path, monkeypatch):
    dst, st, _ = _make(tmp_path, monkeypatch, _engine(tmp_path, "broken", "sys.exit(3)"))
    assert st["accepted"] == 0 and st["error"] and pdfio.page_count(dst) == 3


def test_release_names():
    assert sr.release_os("linux") == "ubuntu" and sr.release_os("darwin") == "macos" and sr.release_os("win32") == "windows"
    assert set(sr.SHA256) == {"ubuntu", "macos", "windows"}


def test_shaded_upscale_keeps_the_scan_in_a_deep_shadow(tmp_path, monkeypatch):
    """upscale_shaded: the model's result on light paper, the plain resize where the paper is darker than lo."""
    import cv2
    import numpy as np
    monkeypatch.setenv("REFOLIO_ESRGAN", _engine(tmp_path, "marked", "u[:] = 0"))
    g = np.full((200, 300), 230, np.uint8)
    g[:, :100] = 90                                          # a deep binding shadow on the left third
    u = sr.upscale_shaded(g, 4)
    base = cv2.resize(g, (1200, 800), interpolation=cv2.INTER_CUBIC)
    assert u.shape == (800, 1200)
    assert np.array_equal(u[:, :200], base[:, :200])          # deep shadow: the scan, resized
    assert u[:, 800:].max() == 0                              # light paper: the model's (here all black) result
