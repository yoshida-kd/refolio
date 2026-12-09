import cv2
import numpy as np

from refolio.illum import clean, view, view_color


def _page(seed=0):
    rng = np.random.default_rng(seed)
    g = np.full((600, 400), 225, np.uint8)
    cv2.putText(g, "Refolio", (40, 300), cv2.FONT_HERSHEY_SIMPLEX, 2.5, 30, 6)
    return np.clip(g + rng.normal(0, 8, g.shape), 0, 255).astype(np.uint8)


def test_fast_clean_keeps_glyphs():
    g = _page()
    a, b = view(clean(g, paper=True)), view(clean(g, paper=True, fast=True))
    ink = (a < 100)
    assert ink.sum() > 1000
    assert (b[ink] < 128).mean() > .98          # the glyph's pixels stay dark
    assert ((a > 200) & (b < 128)).sum() < 50   # and no new dark marks on the paper


def test_fast_view_color_runs():
    bgr = cv2.cvtColor(_page(1), cv2.COLOR_GRAY2BGR)
    assert view_color(bgr, fast=True).shape == bgr.shape
