import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from refolio import dewarp, geometry, gutter, illum, margins, metrics, sr  # noqa: E402
from synth import spread  # noqa: E402


def test_flatten_lifts_shadow_but_keeps_ink():
    g, fold = spread()
    f = illum.flatten(g)
    assert f[50, fold] > 200 > g[50, fold]               # paper in the shadow becomes white
    assert (f < 150).sum() > .8 * (g < 150).sum()          # ink stays ink


def test_split_lands_in_the_gap_not_on_the_darkest_column():
    g, fold = spread()
    s = gutter.find_split(g)
    assert s.method == "band"
    assert 1160 <= s.x <= 1240, s
    assert abs(s.fold - fold) <= 16


def test_edge_cut_tells_a_cut_page_from_a_clean_one():
    g, fold = spread()
    clean = g[:, gutter.find_split(g).x:]
    cut = g[:, fold:]                                       # split at the darkest column: through the first glyphs
    assert metrics.edge_cut(cut, "left") > .5
    assert metrics.edge_cut(clean, "left") < .05


def test_consistent_flags_a_jump():
    xs = [1200, 1202, 1199, 1201, 1290, 1200, 1198, 1203]
    assert gutter.consistent(xs, [2400] * len(xs)) == [4]


def test_skew_roundtrip_and_record():
    g, _ = spread(shadow=0)
    page = g[:, 1240:]
    r, M = geometry.rotate(page, 1.2)
    a = geometry.estimate_skew(r)
    assert abs(a + 1.2) < .15
    rec = geometry.Record("x", "R"); rec.crop(1240, 0, 2400, 1600); rec.affine(M)
    p = np.array([[1500.0, 700.0]])
    assert np.allclose(rec.backward(rec.forward(p)), p, atol=1e-6)


def test_dewarp_straightens_curl_and_roundtrips(tmp_path):
    g, _ = spread(shadow=0, curl=.6)
    page = g[:, 1240:]
    before = metrics.curvature(page)
    out, mx, my, info = dewarp.dewarp(page, "left", stretch=False)
    assert info["lines"] > 0
    assert metrics.curvature(out) < before
    rec = geometry.Record("x", "R"); rec.warp(mx, my, "dewarp")
    p = np.array([[300.0, 400.0], [900.0, 1000.0]])
    assert np.abs(rec.backward(rec.forward(p)) - p).max() < .5
    f = str(tmp_path / "r.json"); rec.save(f)
    r2 = geometry.Record.load(f)
    assert np.allclose(r2.forward(p), rec.forward(p))


def test_glyph_guard_accepts_identity_and_catches_a_changed_glyph():
    g, _ = spread(shadow=0)
    page = g[:, :1160].copy()
    worst, n, bad = sr.glyph_guard(page, page)
    assert n > 50 and not bad
    changed = page.copy()
    changed[120:156, 80:116] = 255                          # erase one glyph
    worst, n, bad = sr.glyph_guard(page, changed)
    assert bad


def test_page_number_and_offsets():
    img = np.full((1600, 1200), 255, np.uint8)
    for i, x in enumerate((560, 600, 640)):
        cv2.rectangle(img, (x, 1520), (x + 24, 1556), 0, -1)
    p = margins.page_number(img)
    assert p and abs(p[0] - 612) < 20 and abs(p[1] - 1538) < 20
    off = margins.book_offsets({"a": (600, 1500), "b": (610, 1510), "c": (620, 1520)})
    assert off["b"] == (0.0, 0.0) and off["a"] == (10.0, 10.0)


def test_crossing_counts_glyphs_cut_by_a_split():
    g, fold = spread()
    assert gutter.crossing(g, fold) > .5                    # through the first glyphs of the right page
    assert gutter.crossing(g, gutter.find_split(g).x) == 0


def test_parse_gpus_from_the_engine_banner():
    err = ("[0 NVIDIA GeForce RTX 3060]  queueC=2[8]  queueG=0[16]  queueT=1[2]\n"
           "[0 NVIDIA GeForce RTX 3060]  bugsbn1=0  bugbilz=0  bugcopc=0  bugihfa=0\n"
           "[1 llvmpipe (LLVM 17.0.6, 256 bits)]  queueC=0[1]  queueG=0[1]  queueT=0[1]\n")
    assert sr.parse_gpus(err) == [(0, "NVIDIA GeForce RTX 3060"), (1, "llvmpipe (LLVM 17.0.6, 256 bits)")]


def test_view_softens_the_deep_shadow_only_around_glyphs():
    f = np.full((80, 80), 245, np.float32)                               # paper (normalised)
    f[30:40, 30:40] = 60                                                 # a stroke
    f[30:40, 40:44] = 160                                                # its faint grey part
    f[5, 5] = 160                                                        # paper texture far from any glyph
    bright, shadow = np.ones_like(f), np.full_like(f, 2.2)
    assert np.array_equal(illum._tone(f, bright), illum._tone(f, bright, soft=None))   # bright paper: as before
    a, b = illum._tone(f, shadow), illum._tone(f, shadow, soft=None)
    assert b[35, 41] == 255 and 0 < a[35, 41] < 255                      # the faint part of a glyph stays grey
    assert a[5, 5] == b[5, 5] == 255                                     # bare paper stays white


def test_view_keeps_the_glyphs_in_the_fold_at_any_resolution():
    # 0.1.1b1 trial (2026-11-30): the same scan kept the first glyphs at the spine at 600 dpi but wiped them at 400 dpi
    # and below (the paper was estimated at the scan's own resolution, and glyphs were found by a fixed 20 px). A
    # spread with grey, grainy glyphs in the fold, at full and half resolution: the glyphs stay at both, about equally
    img, fold = spread(W=4800, H=3200, gap=(2320, 2480), ch=72, shadow=.55)
    rng = np.random.default_rng(1)
    xs = np.arange(img.shape[1])
    near = np.exp(-((xs - fold) / 120.) ** 2)[None, :]
    paper = 255 * (1 - .55 * np.exp(-((xs - fold) / 70.) ** 2))[None, :]
    g = img.astype(np.float32)
    g = g + (paper - g) * .45 * near * (g < paper - 20)              # out of focus in the fold: grey ink
    g = np.clip(g + rng.normal(0, 14, g.shape), 0, 255).astype(np.uint8)
    ink = img < 100
    kept = []
    for f in (1.0, .5):
        a = g if f == 1 else cv2.resize(g, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
        t = ink if f == 1 else cv2.resize(ink.astype(np.uint8), None, fx=f, fy=f, interpolation=cv2.INTER_NEAREST) > 0
        v = illum.view(illum.clean(a, paper=True))
        x0, x1 = int((fold - 10) * f), int((fold + 160) * f)
        dark, tt = v[:, x0:x1] < 160, t[:, x0:x1]
        kept.append(dark[tt].mean())
        assert dark[~tt].mean() < .02                                # the paper stays white
    assert min(kept) > .9 and abs(kept[0] - kept[1]) < .05, kept
