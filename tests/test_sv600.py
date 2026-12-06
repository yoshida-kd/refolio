"""Spreads scanned from above (refolio.sv600) on a synthetic SV600 spread: a book on a black ground whose pages
curve up toward the spine (top and bottom edges bowed, the bottom one with a cusp at the fold), rows of print that
follow the curve, and a hand coming in from the side."""
import cv2
import numpy as np

from refolio import layout, sv600

W, H, FOLD = 4800, 3200, 2400
X0, X1 = 500, 4300                     # the book's outer edges
LINES = np.arange(.12, .9, .06)       # rows of print, as a share of the page's height
SKIN = (110, 140, 200)                # BGR


def edges(x):
    c = np.exp(-np.abs(x - FOLD) / 250.0)
    return 400 - 120 * c - 30 * ((x - FOLD) / 2000.0) ** 2, 2800 + 90 * c + 20 * ((x - FOLD) / 2000.0) ** 2


def spread(hand_to=None):
    """BGR spread; hand_to: the x the fingertip reaches on the left page (None: no hand)."""
    x = np.arange(W, dtype=np.float32)
    top, bot = edges(x)
    y = np.arange(H, dtype=np.float32)[:, None]
    v = (y - top) / (bot - top)
    page = (v >= 0) & (v <= 1) & (x >= X0) & (x <= X1)
    g = np.where(page, 228, 12).astype(np.uint8)
    text = np.zeros_like(page)
    for t in LINES:
        text |= np.abs(v - t) * (bot - top) < 9
    cols = ((x > X0 + 300) & (x < FOLD - 200)) | ((x > FOLD + 200) & (x < X1 - 300))
    cols &= (x.astype(int) // 40) % 3 != 2                 # glyph-like breaks along the row
    g[text & cols & page] = 30
    im = cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)
    if hand_to is not None:
        cv2.ellipse(im, ((X0 + hand_to) // 2 - 150, 1600), ((hand_to - X0) // 2 + 250, 110), 0, 0, 360, SKIN, -1)
    return im


def test_detector():
    im = spread()
    assert sv600.is_sv600(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY))
    flat = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    flat[flat < 40] = 200                                 # the same book on a flatbed's light lid
    assert not sv600.is_sv600(flat)


def test_rows_straight():
    im = spread()
    g = sv600.geometry(im)
    assert g is not None
    for side in "LR":
        assert abs(g[side]["h"] - 2400) < 120             # the page's own height, not the bow's
        page = sv600.rectify(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), g[side], border=255)
        ink = page < 128
        h, w = ink.shape
        # every row of print lies level: its centre the same in every stretch of 200 columns
        prof = [ink[:, a:a + 200].mean(1) for a in range(w // 8, w - w // 8 - 200, 200)]
        rows = [np.nonzero(p > .2)[0] for p in prof]
        cy = []
        for r in rows:
            runs = np.split(r, np.nonzero(np.diff(r) > 1)[0] + 1)
            cy.append([run.mean() for run in runs if len(run)])
        n = min(len(c) for c in cy)
        assert n >= len(LINES) - 1
        spread_y = np.ptp(np.array([c[:n] for c in cy]), axis=0)
        assert spread_y.max() < 6, spread_y


def test_hand_off_print():
    im = spread(hand_to=X0 + 200)                        # the fingers in the margin, 100 px short of the print
    g = sv600.geometry(im)
    m, c = sv600.hand(sv600.rectify(im, g["L"], border=255))
    assert m is not None and c > layout.HAND_ON_PRINT
    assert sv600.hand(sv600.rectify(im, g["R"], border=255))[0] is None


def test_hand_on_print():
    im = spread(hand_to=X0 + 700)                        # over the first glyphs of the rows
    g = sv600.geometry(im)
    m, c = sv600.hand(sv600.rectify(im, g["L"], border=255))
    assert m is not None and c <= layout.HAND_ON_PRINT


def test_grey_scan_has_no_hand():
    im = spread(hand_to=X0 + 200)
    g = sv600.geometry(im)
    gray = sv600.rectify(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), g["L"], border=255)
    assert sv600.hand(gray) == (None, None)


def test_overhead_size():
    assert layout.overhead_size([(140, 213), (150, 205), (146, 216)]) == "a5"   # the 2023 sample (a B6 book)
    assert layout.overhead_size([(200, 300)]) == "a4"
    assert layout.overhead_size([(100, 150)]) == "a6"
    assert layout.overhead_size([(300, 430)]) == "a3"


def _pressed_page(tilt):
    """A straightened page (grey) with rows of glyphs; within 800 px of a finger at the left edge the rows rise
    toward it by `tilt` px per px (the page pressed down by the finger). Returns (page, finger mask)."""
    h, w = 3000, 2400
    g = np.full((h, w), 235, np.uint8)
    tip, cy = 300, 1500
    for y in range(300, 2800, 110):
        for x in range(150, 2300, 70):
            if x % 700 > 640:
                continue                                    # gaps between words
            u = max(0, tip + 800 - x)
            near = np.exp(-.5 * ((y - cy) / 700) ** 2)
            yy = int(round(y - tilt * u * near))
            g[yy - 25:yy + 25, x:x + 50] = 40
            g[yy - 10:yy + 10, x + 15:x + 35] = 235        # not a solid block: a glyph with a hole
    m = np.zeros((h, w), bool)
    cv2.ellipse(m.view(np.uint8), (0, cy), (tip, 160), 0, 0, 360, 1, -1)
    g[m] = 255
    return g, m


def _slope_near(g, m):
    from refolio.rows import page_rows
    ch, rows = page_rows(g)
    ys, xs = np.nonzero(m)
    out = []
    for r in rows:
        G = np.array(r["glyphs"], float)
        mx, my = (G[:, 0] + G[:, 2]) / 2, (G[:, 1] + G[:, 3]) / 2
        k = mx < xs.max() + 800
        if k.sum() >= 4 and abs(my.mean() - ys.mean()) < 600:
            out.append(np.polyfit(mx[k], my[k], 1)[0])
    return float(np.median(np.abs(out)))


def test_press_levels_rows_beside_the_finger():
    g, m = _pressed_page(.05)                              # 40 px over the 800 beside the finger
    assert _slope_near(g, m) > .03
    f = sv600.press(g, m)
    assert f is not None
    assert _slope_near(sv600.unpress(g, f), m) < .01


def test_press_leaves_level_rows_alone():
    g, m = _pressed_page(0.0)
    assert sv600.press(g, m) is None


def test_corner_at_the_spine_is_cut():
    # the bottom edge as seen turns in over the 10 columns beside the fold (the cusp); a finger's dip farther out is
    # not a corner
    n = 300
    top, bot = np.full(n, 30.0), np.full(n, 600.0)
    bot[:10] -= np.linspace(10, 1, 10)
    bot[60:64] -= 8
    hid = np.zeros(n, bool)
    x = np.arange(n)
    pt, pb = np.polyfit(x, top, 1), np.polyfit(x, np.full(n, 600.0), 1)
    c = sv600._corners(top, bot, hid, pt, pb, x, "R")
    assert c["spine"] == "left"
    assert c["cut_bottom"][0] > 5 and c["cut_bottom"][8] >= 1
    assert not any(c["cut_bottom"][12:]) and not any(c["cut_top"])
    # rectify whitens the scan beyond the edge as seen, at the corner only
    g = dict(a=0, b=n, top=list(pt), bottom=list(pb), h=int((600 - 30) * sv600.SC), **c)
    img = np.full((620 * sv600.SC, n * sv600.SC), 200, np.uint8)
    out = sv600.rectify(img, g, border=255)
    assert (out[-20:, :8] == 255).all() and (out[-20:, 200:] == 200).all()


def test_hand_short_of_the_cut_pages_edge():
    # on the cut page white (put beyond the page's edges) can lie between a finger and the image's edge: the finger
    # still comes in from outside
    im = spread(hand_to=X0 + 200)
    page = sv600.rectify(im, sv600.geometry(im)["L"], border=255)
    assert sv600.hand(page)[0] is not None
    cut = cv2.copyMakeBorder(page, 0, 0, 40, 0, cv2.BORDER_CONSTANT, value=(255, 255, 255))
    m, c = sv600.hand(cut)
    assert m is not None and c > layout.HAND_ON_PRINT
