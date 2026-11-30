"""Splitting spreads and laying pages out (refolio/layout.py), on synthetic scans with known truth."""
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from synth import glyph, spread  # noqa: E402

from refolio import layout  # noqa: E402
from refolio.gutter import find_split  # noqa: E402


def _number(img, x, text="- 12 -"):
    h = img.shape[0]
    cv2.putText(img, text, (int(x) - 60, h - 40), cv2.FONT_HERSHEY_SIMPLEX, 1.2, 0, 3)
    return img


def _sideways_page(W=2400, H=1600, ch=36, seed=1):
    """One page turned sideways (a wide table): text rows run across the whole width, no gap in the middle."""
    rng = np.random.default_rng(seed)
    img = np.full((H, W), 255, np.uint8)
    for y in range(120, H - 160, int(ch * 1.6)):
        for x in range(100, W - 100 - ch, int(ch * 1.2)):
            img[y:y + ch, x:x + ch] = np.minimum(img[y:y + ch, x:x + ch], glyph(rng, ch))
    return img


def test_two_page_numbers_make_a_spread_even_in_a_page_by_page_book():
    g, _ = spread(shadow=0)
    _number(g, g.shape[1] * .25)
    _number(g, g.shape[1] * .75, "- 13 -")
    assert layout.is_spread(g, find_split(g), prior="single")


def test_a_sideways_page_with_its_number_in_the_middle_is_one_page():
    g = _number(_sideways_page(), 1200)
    assert not layout.is_spread(g, find_split(g), prior="spread")
    a = layout.analyse(g, "auto", "spread")
    assert not a["spread"] and [p["side"] for p in a["parts"]] == ["S"]


def test_without_evidence_the_book_decides():
    g = _sideways_page()
    sp = find_split(g)
    assert layout.is_spread(g, sp, "spread") and not layout.is_spread(g, sp, "single")


def test_split_halves_and_text_blocks():
    g, truth = spread(shadow=.4)
    a = layout.analyse(g)
    assert a["spread"] and [p["side"] for p in a["parts"]] == ["L", "R"]
    assert 1160 <= a["split"]["x"] <= 1240                  # inside the true gap
    for p in a["parts"]:
        assert p["text"] is not None


def test_choose_size():
    assert layout.choose_size([(147, 209)] * 3)[0] == "a5"
    assert layout.choose_size([(170, 240)] * 3)[0] == "b5"
    name, mm, f = layout.choose_size([(148, 210)], "a4")
    assert name == "a4" and mm == (210, 297) and abs(f - 297 / 210) < 1e-6   # an A5 book enlarged onto A4
    assert layout.choose_size([(290, 200)])[1] == (297, 210)                  # landscape pages: landscape paper


def test_plan_puts_the_text_block_at_the_same_place():
    # three right pages whose text starts at different heights on the paper (the book shifted on the scanner)
    parts = [dict(side="R", x0=0, x1=1000, angle=0, box=[0, 0, 1000, 1400], text=[100, top, 900, 1300])
             for top in (100, 110, 120)]
    an = [dict(w=1000, h=1400, spread=False, split=None, parts=[p]) for p in parts]
    pages, info = layout.plan(an, [200] * 3, dpi_cap=200)        # 127 x 178 mm: B6
    tops = [pg["pos"][1] + p["text"][1] * pg["r"] for pg, p in zip(pages, parts)]
    assert max(tops) - min(tops) <= 1
    assert info["size"] == "b6" and len({pg["canvas"] for pg in pages}) == 1


def test_plan_centres_a_page_far_from_the_others():
    parts = [dict(side="R", x0=0, x1=1000, angle=0, box=[0, 0, 1000, 1400], text=[100, top, 900, 1300])
             for top in (100, 100, 100, 700)]               # the last: a chapter title low on the page
    an = [dict(w=1000, h=1400, spread=False, split=None, parts=[p]) for p in parts]
    pages, _ = layout.plan(an, [200] * 4, dpi_cap=200)
    cw, ch = pages[0]["canvas"]
    assert abs(pages[3]["pos"][1] - (ch - 1400 * pages[3]["r"]) / 2) <= 1


def test_clear_ground_takes_the_wedge_and_leaves_glyphs():
    rng = np.random.default_rng(0)
    img = np.full((1400, 1000), 255, np.uint8)
    pts = np.array([[0, 0], [300, 0], [0, 200]])
    cv2.fillPoly(img, [pts], 0)                              # the scanner ground at the top of the spine
    for x in range(100, 900, 60):
        img[600:640, x:x + 40] = glyph(rng, 40)
    img[300:1100, 20:24] = 255                               # nothing at the edge besides the wedge
    out = layout.clear_ground(img)
    assert (out[:50, :50] == 255).all()
    assert np.array_equal(out[580:660], img[580:660])       # glyph rows unchanged


def test_clear_ground_takes_a_wedge_off_the_edge_with_its_tail_and_fringe():
    rng = np.random.default_rng(1)
    img = np.full((1400, 1000), 255, np.uint8)
    pts = np.array([[1000, 12], [520, 14], [1000, 70]])      # below a white strip (the lid), tapering to a tip
    cv2.fillPoly(img, [pts], 0)
    cv2.polylines(img, [pts], True, 170, 3)                  # its grey fringe
    for x in range(100, 900, 60):
        img[600:640, x:x + 40] = glyph(rng, 40)
    out = layout.clear_ground(img)
    assert (out[:120] == 255).all()
    assert np.array_equal(out[580:660], img[580:660])


def test_page_order_for_right_bound_books():
    parts = [dict(side=s, x0=0, x1=1000, angle=0, box=[0, 0, 1000, 1400], text=None) for s in ("L", "R")]
    an = [dict(w=2000, h=1400, spread=True, split=None, parts=parts)]
    left, _ = layout.plan(an, [200], binding="left")
    right, _ = layout.plan(an, [200], binding="right")
    assert [p["side"] for p in left] == ["L", "R"] and [p["side"] for p in right] == ["R", "L"]


def test_curl_is_flattened_and_cut_matches_the_analysis():
    g, _ = spread(curl=1.5, shadow=.3)
    a = layout.analyse(g)
    assert all(p["dewarp"] for p in a["parts"])
    flat = layout.analyse(g, dewarp="off")
    assert not any(p["dewarp"] for p in flat["parts"])
    for p in a["parts"]:
        c = layout.cut(g, p, base=g)
        assert c.shape == (p["box"][3] - p["box"][1], p["box"][2] - p["box"][0])
        c2 = layout.cut(cv2.resize(g, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC), p, s=2.0, base=g)
        assert abs(c2.shape[0] - 2 * c.shape[0]) <= 2 and abs(c2.shape[1] - 2 * c.shape[1]) <= 2


def _outer_page(seed=2):
    rng = np.random.default_rng(seed)
    img = np.full((1400, 1000), 255, np.uint8)
    for y in range(200, 1200, 60):
        for x in range(200, 900, 50):
            img[y:y + 40, x:x + 40] = glyph(rng, 40)
    return img


def test_clear_outer_wipes_the_other_pages_edges_and_keeps_glyphs():
    img = _outer_page()
    for x in (40, 70):                                       # two broken stripes beyond the outer edge
        for y in range(100, 1300, 90):
            img[y:y + 60, x:x + 5] = 60
    part = dict(side="L", text=[200, 200, 900, 1200])
    out = layout.clear_outer(img, part)
    assert (out[:, :150] == 255).all()
    assert np.array_equal(out[:, 150:], img[:, 150:])


def test_clear_outer_stops_before_a_page_number_at_the_outer_corner():
    img = _outer_page()
    cv2.putText(img, "212", (40, 1320), cv2.FONT_HERSHEY_SIMPLEX, 1.4, 0, 3)
    part = dict(side="L", text=[200, 200, 900, 1200])
    out = layout.clear_outer(img, part)
    assert np.array_equal(out[1270:1340, 30:150], img[1270:1340, 30:150])
