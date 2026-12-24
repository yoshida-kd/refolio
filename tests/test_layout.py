"""Splitting spreads and laying pages out (refolio/layout.py), on synthetic scans with known truth."""
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from synth import glyph, spread  # noqa: E402

from refolio import layout  # noqa: E402
from refolio.geometry import rotate  # noqa: E402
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


def test_plan_centres_a_page_with_only_a_few_marks():
    # METI 2010 258_L: one name and a rule; its text block's start of line is not the book's, and the page went
    # against the spine
    parts = [dict(side="L", x0=0, x1=900, angle=0, box=[0, 0, 900, 1300], text=[100, 100, 800, 1200], text_n=500)
             for _ in range(3)]
    parts.append(dict(side="L", x0=0, x1=1000, angle=0, box=[0, 0, 1000, 1300], text=[550, 300, 750, 1200],
                      text_n=24))                             # its paper wider, and placed from the spine: off it
    an = [dict(w=1000, h=1300, spread=True, split=None, parts=[p]) for p in parts]
    pages, _ = layout.plan(an, [200] * 4, dpi_cap=200)
    cw, ch = pages[0]["canvas"]
    assert abs(pages[3]["pos"][0] - (cw - 1000 * pages[3]["r"]) / 2) <= 1
    assert abs(pages[3]["pos"][1] - (ch - 1300 * pages[3]["r"]) / 2) <= 1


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


def test_clear_outer_is_not_stopped_by_a_corner_wedge_or_grain():
    """The margin is wiped although a black wedge of the scanner ground sits in the bottom corner a few pixels above
    the edge (METI 2011 index_20_L), and although its grain, joined, is a chain of clumps with a piece of a stripe
    beside them (2015 index_4_L)."""
    rng = np.random.default_rng(7)
    img = _outer_page()                                       # text block x 200-900, y 200-1200
    for x in (40, 70):                                       # the other pages' edges
        for y in range(100, 1300, 90):
            img[y:y + 60, x:x + 5] = 60
    tri = np.tri(30, 60, 0, dtype=bool)[::-1]                 # a wedge 60 px wide, 5 px above the bottom
    img[1365:1395, 10:70][tri[:, ::-1]] = 0
    img[300:1100, 90:150] = np.minimum(img[300:1100, 90:150], _grain(rng, (800, 60)))
    part = dict(side="L", text=[200, 200, 900, 1200])
    out = layout.clear_outer(img, part)
    assert (out[:, :150] == 255).mean() > .98
    assert np.array_equal(out[:, 180:], img[:, 180:])


def test_clear_outer_leaves_a_page_whose_text_reaches_the_edge():
    img = _outer_page()
    part = dict(side="L", text=[21, 200, 900, 1200])         # the band to wipe would be 1 px (it crashed OpenCV)
    assert layout.clear_outer(img, part) is img


def test_clear_outer_stops_before_a_page_number_at_the_outer_corner():
    img = _outer_page()
    cv2.putText(img, "212", (40, 1320), cv2.FONT_HERSHEY_SIMPLEX, 1.4, 0, 3)
    part = dict(side="L", text=[200, 200, 900, 1200])
    out = layout.clear_outer(img, part)
    assert np.array_equal(out[1270:1340, 30:150], img[1270:1340, 30:150])


def _grain(rng, shape):
    """Grain of a binding shadow after view: glyph-sized grey-and-dark specks in a light grey field."""
    g = np.where(rng.random(shape) < .35, 200, 255).astype(np.uint8)
    for _ in range(shape[0] * shape[1] // 900):
        y, x = rng.integers(0, shape[0] - 14), rng.integers(0, shape[1] - 14)
        g[y:y + rng.integers(6, 14), x:x + rng.integers(6, 14)] = 90
    return g


def test_clear_outer_wipes_grain_at_the_outer_edge_and_keeps_glyphs():
    """Glyph-sized specks of grain along the outer edge do not stop the wipe (METI 2009 160_L)."""
    rng = np.random.default_rng(5)
    img = _outer_page()
    img[:, 20:110] = _grain(rng, (1400, 90))
    part = dict(side="L", text=[200, 200, 900, 1200])
    out = layout.clear_outer(img, part)
    assert (out[:, :150] == 255).all()
    assert np.array_equal(out[:, 150:], img[:, 150:])


def test_clear_spine_wipes_the_grain_beyond_the_text_and_the_wedge_and_keeps_print():
    """At the spine of a left page: a strip of grain beside the last column and a grey wedge above the text go;
    every glyph stays, also one sunk in grain at the end of a line inside the text block."""
    rng = np.random.default_rng(6)
    img = _outer_page()                                       # text block x 200-900, y 200-1200
    img[:, 930:990] = _grain(rng, (1400, 60))                 # the grain beyond the last column
    wedge = _grain(rng, (150, 300))
    img[20:170, 690:990] = np.minimum(img[20:170, 690:990], wedge)
    sunk = img[620:660, 850:890].copy()
    img[600:680, 830:900] = np.minimum(img[600:680, 830:900], _grain(rng, (80, 70)))
    img[620:660, 850:890] = np.minimum(img[620:660, 850:890], sunk)
    before = img.copy()
    part = dict(side="L", text=[200, 200, 900, 1200])
    out = layout.clear_spine(img, part)
    ink = before < 128
    glyphs = np.zeros_like(ink)
    glyphs[200:1200, 200:890] = ink[200:1200, 200:890]
    assert ((out < 128) | ~glyphs).all()                      # no glyph pixel wiped, the sunk one either
    assert (out[180:1220, 940:1000] == 255).mean() > .95      # the grain beside the text
    assert (out[20:150, 700:1000] == 255).mean() > .95        # the wedge above it


def test_clear_spine_wipes_a_wedge_whose_dark_core_is_glyph_sized():
    """The wedge in the top corner at the spine: a dark core of glyph size on near-white paper, a few pixels short of
    the edges, over the text's spine side (METI 2010 18_L: taken for a glyph, and the wedge stayed). It goes; the
    glyphs stay."""
    img = _outer_page()                                       # text block x 200-900, y 200-1200, glyphs 40 px
    tri = np.tri(60, 70, 10, dtype=bool)[:, ::-1]             # 70 x 60, the right angle at the top right
    img[12:72, 922:992][tri] = 50
    gx = np.linspace(255, 238, 60).astype(np.uint8)           # its faint fringe, lighter than 230
    img[12:90, 862:922] = np.minimum(img[12:90, 862:922], gx[None, ::-1])
    part = dict(side="L", text=[200, 200, 900, 1200])
    out = layout.clear_spine(img, part)
    assert (out[12:72, 922:992] == 255).all()
    assert np.array_equal(out[190:1210], img[190:1210])


def test_clear_spine_wipes_a_sparse_wedge_reaching_into_the_block_and_on_a_page_with_little_print():
    """A wedge whose sparse dark core (hatched, under .3 of its box) runs from the top a glyph into the text block's
    rows (METI 2010 136_L); and the same wedge on a page with one line of print, far from the spine (2009 0_L)."""
    img = _outer_page()                                       # text block x 200-900, y 200-1200
    core = np.zeros((230, 70), bool)
    core[::6] = True                                          # hatched: 1/6 filled
    core[:, ::12] = True
    img[12:242, 915:985][core] = 60
    part = dict(side="L", text=[200, 200, 990, 1200])     # the block's end at the core (136_L)
    out = layout.clear_spine(img, part)
    assert (out[12:242, 915:985] == 255).mean() > .98
    assert np.array_equal(out[190:1210, :900], img[190:1210, :900])
    blank = np.full_like(img, 255)
    blank[600:640, 200:500] = _outer_page()[600:640, 200:500]
    blank[12:242, 915:985][core] = 60
    out = layout.clear_spine(blank, part)
    assert (out[12:242, 915:985] == 255).mean() > .98


def test_clear_spine_wipes_grain_from_the_corner_down_the_edge_beside_a_sunk_glyph():
    """Grain in the top corner at the spine that runs down the edge into the text's width, past the first lines and
    beside a glyph sunk at the end of one (METI 2009 160_L): the grain goes, the glyph stays."""
    rng = np.random.default_rng(8)
    img = _outer_page()                                       # glyph rows from y 200, last column x 850-890
    img[195:305, 750:900] = 255                               # the first two lines are shorter
    glyphs = img < 128
    field = np.where(rng.random((600, 240)) < .5, 200, 255).astype(np.uint8)
    for _ in range(100):                                      # specks well under a glyph
        y, x = rng.integers(0, 592), rng.integers(0, 232)
        field[y:y + rng.integers(3, 8), x:x + rng.integers(3, 8)] = 90
    field[290:, :180] = 255                                   # below the corner it narrows to the edge
    img[10:610, 760:1000] = np.minimum(img[10:610, 760:1000], field)
    part = dict(side="L", text=[200, 200, 900, 1200])
    out = layout.clear_spine(img, part)
    assert ((out < 128) | ~glyphs).all()
    assert (out[200:300, 760:900] == 255).mean() > .95        # inside the text's width, in the block's rows
    assert (out[10:600, 940:1000] == 255).mean() > .95        # down the edge, beside the glyphs


def test_clear_spine_wipes_a_wedge_a_little_below_the_top_on_a_page_of_small_print():
    """Small print (glyphs 16 px) and the wedge's patch starting 38 px (2.7% of the height) below the top, its dark
    core wholly above the text block, which reaches the spine (METI 2009 232_L: 57 px at half size, glyphs read as
    27 px after the deep shadow's smoothing changed; the wedge stayed). It goes; the glyphs stay."""
    rng = np.random.default_rng(9)
    img = np.full((1400, 1000), 255, np.uint8)
    for y in range(200, 1200, 24):
        for x in range(200, 980, 20):
            img[y:y + 16, x:x + 16] = glyph(rng, 16)
    img[38:180, 880:995] = 200                                # the grey patch
    img[45:170, 930:990] = 50                                 # its dark core, 8 glyphs high
    part = dict(side="L", text=[200, 200, 995, 1200])
    out = layout.clear_spine(img, part)
    assert (out[38:180, 880:995] == 255).mean() > .98
    assert np.array_equal(out[195:1205], img[195:1205])


def test_clear_spine_wipes_a_piece_of_the_streak_along_the_spine_edge():
    """A dark piece of the streak along the spine edge, a third of a glyph wide and 1.5 high, 8 px short of the edge
    in the rows of the text (METI 2010 46_R): it was taken for print and the band beside it stayed. It goes; the
    glyphs stay."""
    img = _outer_page()                                       # text block x 200-900, glyphs 40 px
    img[600:660, 980:992] = 60
    img[700:720, 975:979] = 90                                # a speck of the band beside it
    part = dict(side="L", text=[200, 200, 900, 1200])
    out = layout.clear_spine(img, part)
    assert (out[560:740, 940:1000] == 255).all()
    assert np.array_equal(out[190:1210, :900], img[190:1210, :900])


def test_clear_spine_wipes_a_small_wedge_against_the_spine_edge():
    """A small dark triangle in the top corner, 9 px short of the spine edge, its patch under a glyph's square (METI
    2010 22_L): it was kept as a glyph. It goes; the glyphs stay."""
    img = _outer_page()                                       # text block x 200-900, y 200-1200
    tri = np.tri(46, 40, 0, dtype=bool)[::-1, ::-1]           # the right angle at the top right
    img[20:66, 951:991][tri] = 60
    part = dict(side="L", text=[200, 200, 900, 1200])
    out = layout.clear_spine(img, part)
    assert (out[10:80, 940:1000] == 255).all()
    assert np.array_equal(out[190:1210], img[190:1210])


def test_clear_spine_keeps_a_glyph_in_the_shadow_that_the_block_edge_runs_through():
    """A glyph sunk in the grey of the shadow, alone at the spine end of its line, that the text block's spine side
    runs through (METI 2010 208_R: 審 of 審査官, three in the column, under the 99th percentile of the box): kept
    whole, not cut at the block's edge; the grey beyond it goes."""
    img = _outer_page()                                       # text block x 200-900, y 200-1200
    img[600:680, 700:1000] = 255                              # the line ends at 690, then the glyph at the spine
    img[580:700, 820:1000] = 200                              # the shadow's grey
    img[620:660, 880:920] = _outer_page(seed=3)[200:240, 200:240]
    glyph_px = img[620:660, 880:920] < 128
    part = dict(side="L", text=[200, 200, 900, 1200])
    out = layout.clear_spine(img, part)
    assert (out[620:660, 880:920][glyph_px] < 128).all()
    assert (out[590:690, 960:1000] == 255).all()


def test_clear_spine_keeps_a_light_running_head_in_thin_pieces():
    """A running head above the text block in the spine half whose glyphs view broke into thin strokes, none of
    glyph size (METI 2011-2020 特許庁): it stays; the wedge test above still holds."""
    img = _outer_page()                                       # text block x 200-900, y 200-1200, glyphs 40 px
    for x0 in (600, 660, 720):                                # three glyphs, each of five strokes 3 px wide
        for x in range(x0, x0 + 40, 9):
            img[100:140, x:x + 3] = 100
    part = dict(side="L", text=[200, 200, 900, 1200])
    out = layout.clear_spine(img, part)
    assert np.array_equal(out[90:150, 590:770], img[90:150, 590:770])


def test_clear_edges_wipes_the_page_edge_and_keeps_rules_and_folios():
    # a single-page scan (0.1.2b1 trial, ch.11 p. 10): the page's edge left as an L at a corner and a broken line
    # along the bottom, both touching the border; a rule printed in the top margin and a page number stay
    img = _outer_page()
    h, w = img.shape
    img[0:3, 0:300] = 60                                     # the top edge with the corner's L
    img[0:200, 0:3] = 60
    for x in range(300, 900, 60):                            # a broken bottom edge
        img[h - 3:h, x:x + 40] = 70
    img[140:146, 200:900] = 40                               # a rule under a heading, 140 px in
    cv2.putText(img, "212", (500, h - 40), cv2.FONT_HERSHEY_SIMPLEX, 1.4, 0, 3)
    part = dict(side="S", text=[200, 200, 900, 1200])
    out = layout.clear_edges(img, part)
    assert (out[0:3, 0:300] == 255).all() and (out[0:200, 0:3] == 255).all()
    assert (out[h - 3:h, 300:900] == 255).all()
    assert np.array_equal(out[130:160, 200:900], img[130:160, 200:900])   # the printed rule
    assert np.array_equal(out[h - 90:h - 20, 480:600], img[h - 90:h - 20, 480:600])   # the page number


def test_layout_images_dewarp_grid_sends_marks_to_the_output(tmp_path):
    """A right page with page curl at the spine, flattened (--dewarp on): the grid file sends marks in the curl (near
    the spine) to where they are in the output and in the plain output, within 4 px (a square in the curl is stretched
    unevenly, so its centre of ink moves a little off the mapped centre), and the grid's edge rows and columns carry
    on from the inside (METI 2009 50_R: the column at x = 0 had drifted by hundreds of pixels)."""
    import csv
    import json
    from refolio.book import layout_images
    from refolio.cli import _write
    g = spread(W=2400, H=1700, shadow=.3, curl=1.5)[0][:, 1200:].copy()
    marks = [(150, 400), (150, 1300), (200, 850), (700, 850)]               # the first two in the curl
    for x, y in marks:
        g[y - 14:y + 14, x - 14:x + 14] = 0
    path = str(tmp_path / "p_R.png")
    cv2.imwrite(path, g)
    rows, _ = layout_images([path], str(tmp_path / "out"), src_dpi=200, dpi=200, workers=1, dewarp="on",
                            plain_dir=str(tmp_path / "plain"), grid_dir=str(tmp_path / "grid"))
    _write(rows, str(tmp_path / "map.csv"))
    r = next(csv.DictReader(open(tmp_path / "map.csv")))
    assert r["grid"] == "grid/p_R.json" and r["dewarp"]
    G = json.load(open(tmp_path / r["grid"]))
    X, Y, s = np.array(G["x"]), np.array(G["y"]), G["step"]

    def at(a, x, y):
        i, j, fy, fx = int(y // s), int(x // s), y / s - y // s, x / s - x // s
        return (a[i, j] * (1 - fx) * (1 - fy) + a[i, j + 1] * fx * (1 - fy) + a[i + 1, j] * (1 - fx) * fy
                + a[i + 1, j + 1] * fx * fy)
    for d in ("out", "plain"):
        out = cv2.imread(str(tmp_path / d / "p_R.jpg"), cv2.IMREAD_GRAYSCALE)
        solid = cv2.morphologyEx((out < 100).astype(np.uint8), cv2.MORPH_OPEN, np.ones((19, 19), np.uint8))
        n, _, st, cen = cv2.connectedComponentsWithStats(solid)
        cen = cen[1:]
        for x, y in marks:
            p = np.array([at(X, x, y), at(Y, x, y)])
            dist = np.hypot(*(cen - p).T)
            assert dist.min() < 4, (d, x, y, dist.min())
    # the edges follow the inside (no drift at x = 0; it was hundreds of pixels): within 8 px of the straight
    # continuation, as the lines now bend most at the spine edge (5.5 px here)
    for a in (X, Y):
        assert np.abs(a[:, 0] - (2 * a[:, 1] - a[:, 2])).max() < 8 and np.abs(a[0] - (2 * a[1] - a[2])).max() < 8
        assert np.abs(a[:, -1] - (2 * a[:, -2] - a[:, -3])).max() < 8 and np.abs(a[-1] - (2 * a[-2] - a[-3])).max() < 8


def test_layout_images_map_points_to_the_output(tmp_path):
    """Pages already cut out of a spread (_L / _R), one of them askew: every page on one paper size, and the map
    sends a mark in the source to where it is in the output."""
    import csv
    from refolio.book import layout_images
    from refolio.cli import _write
    g = spread(W=2400, H=1700, shadow=0)[0]
    marks = {"p_L": (700, 600), "p_R": (1700, 900)}
    paths = []
    for name, (x0, x1) in (("p_L", (0, 1200)), ("p_R", (1200, 2400))):
        page = g[:, x0:x1].copy()
        mx, my = marks[name]
        page[my - 25:my + 25, mx - x0 - 25:mx - x0 + 25] = 0             # a solid mark inside the text
        marks[name] = (mx - x0, my)
        if name == "p_R":
            page, _ = rotate(page, 1.0)                                   # askew: deskew turns it back
            M = cv2.getRotationMatrix2D((page.shape[1] / 2, page.shape[0] / 2), 1.0, 1)
            marks[name] = tuple(M @ [*marks[name], 1])
        paths.append(str(tmp_path / f"{name}.png"))
        cv2.imwrite(paths[-1], page)
    rows, info = layout_images(paths, str(tmp_path / "out"), src_dpi=200, dpi=200, workers=1,
                               plain_dir=str(tmp_path / "plain"))
    _write(rows, str(tmp_path / "map.csv"))
    rows = list(csv.DictReader(open(tmp_path / "map.csv")))
    assert {(r["out_w"], r["out_h"]) for r in rows} == {(rows[0]["out_w"], rows[0]["out_h"])}
    assert any(abs(float(r["angle"])) > .5 for r in rows)                  # the askew page was turned
    for r in rows:
        name = r["name"][:-4]
        out = cv2.imread(str(tmp_path / "out" / f"{name}.jpg"), cv2.IMREAD_GRAYSCALE)
        plain = cv2.imread(str(tmp_path / "plain" / f"{name}.jpg"), cv2.IMREAD_GRAYSCALE)
        assert plain.shape == out.shape
        a, b, c, d, e, f = (float(r[k]) for k in "abcdef")
        x, y = marks[name]
        px, py = a * x + b * y + c, d * x + e * y + f
        k = max(3, round(40 * a)) | 1
        solid = cv2.morphologyEx((out < 128).astype(np.uint8), cv2.MORPH_OPEN, np.ones((k, k), np.uint8))
        ys, xs = np.nonzero(solid)
        assert len(xs), name
        assert abs(xs.mean() - px) < 3 and abs(ys.mean() - py) < 3, (name, xs.mean(), ys.mean(), px, py)
        ys, xs = np.nonzero(cv2.morphologyEx((plain < 128).astype(np.uint8), cv2.MORPH_OPEN, np.ones((k, k), np.uint8)))
        assert abs(xs.mean() - px) < 3 and abs(ys.mean() - py) < 3, ("plain", name)
        assert int(r["lost_text"]) == 0


def test_layout_images_makes_a_sheared_rule_upright_and_maps_through_the_shear(tmp_path):
    """A page sheared by the scan (the lines level, the column rule leaning 0.6 deg, as METI 2019): the rule comes
    out upright, the map's shear is recorded and a mark still lands where the map says."""
    import csv
    from refolio.book import layout_images
    from refolio.cli import _write
    from refolio.geometry import vertical_lean
    page = spread(W=2400, H=1700, shadow=0)[0][:, 1200:].copy()
    h, w = page.shape
    page[150:h - 150, w // 2 - 2:w // 2 + 2] = 0                            # a column rule, full height
    mark = (300, 800)
    page[mark[1] - 25:mark[1] + 25, mark[0] - 25:mark[0] + 25] = 0
    k = .0105                                                                # tan 0.6 deg
    S = np.float64([[1, k, -k * h / 2], [0, 1, 0]])
    page = cv2.warpAffine(page, S, (w, h), flags=cv2.INTER_CUBIC, borderValue=255)
    mark = tuple(S @ [*mark, 1])
    path = str(tmp_path / "p_R.png")
    cv2.imwrite(path, page)
    rows, _ = layout_images([path], str(tmp_path / "out"), src_dpi=200, dpi=200, workers=1)
    _write(rows, str(tmp_path / "map.csv"))
    r = next(csv.DictReader(open(tmp_path / "map.csv")))
    assert float(r["shear"]) < -.005, r["shear"]                           # recorded (less what the turn took)
    out = cv2.imread(str(tmp_path / "out" / "p_R.jpg"), cv2.IMREAD_GRAYSCALE)
    assert abs(vertical_lean(out)) < .001
    a, b, c, d, e, f = (float(r[v]) for v in "abcdef")
    px, py = a * mark[0] + b * mark[1] + c, d * mark[0] + e * mark[1] + f
    solid = cv2.morphologyEx((out < 128).astype(np.uint8), cv2.MORPH_OPEN, np.ones((31, 31), np.uint8))
    ys, xs = np.nonzero(solid)
    assert abs(xs.mean() - px) < 3 and abs(ys.mean() - py) < 3, (xs.mean(), ys.mean(), px, py)


def test_tabs_find_a_thumb_tab_and_not_lines_of_print():
    """A grey block with white glyphs (a thumb tab) is found; lines of glyph-like print are not."""
    rng = np.random.default_rng(3)
    ch = 20
    img = np.full((600, 400), 255, np.uint8)
    for y in range(40, 560, 32):
        for x in range(40, 260, 24):
            img[y:y + ch, x:x + ch] = np.minimum(img[y:y + ch, x:x + ch], glyph(rng, ch))
    tab = np.full((150, 50), 140, np.uint8)
    tab[::3, ::2] = 90                                                      # grain
    for y in (15, 80):
        tab[y:y + 40, 8:42] = np.where(glyph(rng, 40)[:, 3:37] < 128, 255, tab[y:y + 40, 8:42])
    img[200:350, 340:390] = tab
    found = layout.tabs(img < layout.TAB_GREY, ch)
    assert len(found) == 1
    x0, y0, x1, y1 = found[0]
    assert x0 >= 335 and y0 >= 195 and x1 <= 395 and y1 <= 355


def test_tabs_find_a_light_thumb_tab():
    """A tab whose grey ground is half white in fine grain (METI 2008-2022: .45 to .60 not white) is found."""
    rng = np.random.default_rng(5)
    ch = 20
    img = np.full((600, 400), 255, np.uint8)
    tab = np.full((150, 50), 140, np.uint8)
    yy, xx = np.mgrid[:150, :50]
    tab[((yy + xx) % 2 == 0) & (yy % 4 != 0)] = 255                          # fine white grain, no white path through it
    for y in (15, 80):
        tab[y:y + 40, 8:42] = np.where(glyph(rng, 40)[:, 3:37] < 128, 255, tab[y:y + 40, 8:42])
    img[200:350, 340:390] = tab
    mask = img < layout.TAB_GREY
    assert .4 < mask[200:350, 340:390].mean() < .6
    assert len(layout.tabs(mask, ch)) == 1


def test_clear_outer_keeps_a_thumb_tab():
    rng = np.random.default_rng(4)
    ch = 20
    img = np.full((800, 600), 255, np.uint8)
    for y in range(100, 700, 32):
        for x in range(150, 500, 24):
            img[y:y + ch, x:x + ch] = np.minimum(img[y:y + ch, x:x + ch], glyph(rng, ch))
    tab = np.full((150, 50), 140, np.uint8)
    for y in (15, 80):
        tab[y:y + 40, 8:42] = np.where(glyph(rng, 40)[:, 3:37] < 128, 255, tab[y:y + 40, 8:42])
    img[300:450, 20:70] = tab
    part = dict(side="L", text=[150, 100, 500, 700])
    out = layout.clear_outer(img, part)
    assert (out[300:450, 20:70] == img[300:450, 20:70]).all()


def test_tabs_find_a_tab_whose_glyph_runs_off_the_paper():
    """A glyph cut by the paper's edge runs into the light rim around the tab; it is still a white glyph of its own
    (METI 2010 0_R 本: the tab had passed on a speck of grain only)."""
    rng = np.random.default_rng(6)
    ch = 20
    img = np.full((600, 400), 255, np.uint8)
    tab = np.full((150, 44), 120, np.uint8)
    tab[15:55, 8:44] = np.where(glyph(rng, 40)[:, 4:40] < 128, 255, tab[15:55, 8:44])
    tab[30:34, 20:44] = 255                                                     # a stroke runs off the edge
    tab[80:120, 5:39] = np.where(glyph(rng, 40)[:, 3:37] < 128, 255, tab[80:120, 5:39])
    img[200:350, 340:384] = tab                                                 # white paper beyond it
    mask = img < layout.TAB_GREY
    assert len(layout.tabs(mask, ch)) == 1


def test_open_line_matches_opencv():
    # layout.open_line: OpenCV's opening by a row or column line, the same pixels (random images, edges included)
    import cv2
    import numpy as np
    from refolio.layout import open_line
    rng = np.random.default_rng(1)
    for _ in range(200):
        h, w = rng.integers(5, 60, 2)
        d = (rng.random((h, w)) < rng.random()).astype(np.uint8)
        for axis in (0, 1):
            n = int(rng.integers(1, (h if axis == 0 else w) + 3))
            ker = np.ones((n, 1) if axis == 0 else (1, n), np.uint8)
            assert np.array_equal(open_line(d, n, axis), cv2.morphologyEx(d, cv2.MORPH_OPEN, ker))


def test_png_tones_round_trip(tmp_path):
    """layout --compact: the 2-bit PNG reads back as the 4 tones of make --compact (0, 85, 170, 255), any width."""
    import cv2
    import numpy as np
    from refolio.book import write_png_tones
    rng = np.random.default_rng(0)
    for w in (1, 6, 33):
        g = rng.integers(0, 256, (7, w), dtype=np.uint8)
        p = tmp_path / f"t{w}.png"
        write_png_tones(str(p), g)
        back = cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
        want = (((g.astype(np.uint16) * 3 + 127) // 255) * 85).astype(np.uint8)
        assert back.dtype == np.uint8 and np.array_equal(back, want)


def test_a_line_that_bends_against_its_neighbours_is_left_out():
    """Faint pages: two rows joined into one line gave the opposite bend and tore a name (METI 2022 126_L)."""
    from refolio.dewarp import _agreeing
    good = [[(y, .1 * gx * y / 100) for y in (100, 200, 300, 400, 500)] for gx in range(10)]
    bad = [src + [(250, -3.0 * gx)] if gx > 4 else src + [(250, 0.0)] for gx, src in enumerate(good)]
    assert _agreeing(good, 8) == good                                 # a bend that changes down the page stays
    assert _agreeing(bad, 8) == good                                  # the line is out in all its columns
    few = [[(100, 0.0), (200, 30.0)]]
    assert _agreeing(few, 8) == few                                   # too few lines to say which is wrong


def test_glyphs_joined_by_the_shadows_grain_are_parted():
    from refolio.dewarp import _parted
    m = np.zeros((200, 300), bool)
    for x in (20, 60, 100):
        m[50:78, x:x + 26] = True
    thin = m.copy()
    thin[76:82, 20:126] = True                         # grain that joins the three glyphs
    thin[120:148, 200:226] = True                      # a glyph of light strokes only
    out = _parted(thin, m, 28)
    assert (out[:100] == m[:100]).all() and out[120:148, 200:226].all()


def test_the_bend_of_a_far_line_is_not_given_to_straight_ones():
    from refolio.dewarp import _nearby
    ch, ys = 50, np.arange(200) * 16.
    # columns 0-9: straight lines all the way down; 10-14 (the spine): one bent line at the foot
    samples = [[(y, 0.) for y in range(100, 3100, 100)] for _ in range(10)] + [[(3000., -40.), (3100., -40.)] for _ in range(5)]
    dy = np.zeros((200, 15), np.float32)
    dy[:, 10:] = -40
    out = _nearby(dy, samples, ys, ch, "right")
    assert abs(out[:150]).max() == 0 and (out[188:, 10:] == -40).all()
    assert (_nearby(dy[:, ::-1], samples[::-1], ys, ch, "left") == out[:, ::-1]).all()
