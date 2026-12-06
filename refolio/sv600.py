"""Spreads scanned from above (an overhead book scanner such as the ScanSnap SV600): the open book lies on a black
ground, its pages curve up toward the spine, the stack of page edges shows at the outer sides, and the hands that
hold the pages flat are in the picture.

The page is straightened between its own top and bottom edges, column by column (y -> (y - top(x)) / (bottom(x) -
top(x))): only coordinates move (cv2.remap), never the shades of a glyph. The edges are those of the top sheet:
from inside the page outward, the first run of bright rows (the stack of edges behind it is grey, the ground black).
The fold is where the bottom edge has its cusp. A page's columns run from the fold outward until an edge jumps off
its course (the stack of page edges at the outer side).

Hands: skin by colour, only where it comes in from outside the page (a photograph's wood or faces in the middle of a
page are not hands), widened over the finger's soft shadow but never toward print. The page's brightness is
measured without them, and they are white in the output (the paper is white there anyway). A hand on the print is
reported, never painted over.

Checked on 22 spreads of METI 2023 (samples/sv600, SV600 colour 600 dpi): all straightened level; 17 pages with a
hand, none on print; a colour advert page not taken for a hand. The detector (is_sv600): every side of the frame at
least 25% black: 42-68% on the 22 spreads, 0% on at least one side of 157 flatbed pages of METI 1965-2025."""
import cv2
import numpy as np

SC = 8              # the outline is found on a 1/8 image (600 dpi -> 75 dpi)
FRAME = .04         # is_sv600: the band of the frame looked at, as a share of the shorter side
FRAME_DARK = .25    # is_sv600: each side of the frame at least this share black (< 40)
FOLD_GAP = 2        # columns of the 1/SC image (16 px at 600 dpi) left out at the fold when no crease line is seen
RIM = 40            # hand: px at 600 dpi (1.7 mm) of the finger's shadow, taken with the hand
REACH_INK = 2000    # hand: px of print (600 dpi) shallower than the fingertip that put it over the print (~4 glyphs)
GROUND_DARK = 50    # rectify: the ground is darker than this (the cloth is ~15; a grey index tab ~90)
GROUND_BAND = 64    # rectify: px (600 dpi) from the straightened page's edges where the ground can come in
PRESS_BAND = 800    # press: px (600 dpi) beside the fingertip that the finger bends; the next band is the reference
PRESS_ROWS = 3      # press: rows measured beside the finger
PRESS_T = 3.0       # press: the rows' mean bend over its standard error needed
PRESS_SIZE = .15    # press: the mean bend at the fingertip needed, in glyph heights
PRESS_PRIOR = .5    # press: weight of "no shift" where few glyphs are near
PRESS_MIN = .05     # press: shifts under this share of a glyph are left alone
SPINE_CUT = 40      # geometry: columns of the 1/SC image from the spine where the corners' edges are followed
CREASE_GAP = 6      # rectify: px (600 dpi) on the page's side of the crease whitened with it (the dark line)
CUT_MAX = 24.0      # geometry: at most this (1/SC px, 190 px at 600 dpi) is cut at a corner
CUT_MIN = 1.0       # geometry: an edge less than this (1/SC px) inside its fit is on it
SHADE_COLS = 15     # outline: columns of the 1/SC image beside a hand where its shadow may darken the page
HID_BELOW = 12      # outline: rows of the 1/SC image below the bottom edge where a hand hides it
HAND_MIN = 200      # hand: px at 1/4 size (0.06 cm2 at 600 dpi); a fingertip at the page edge is ~340
OUT_GAP = 3         # hand: px at 1/4 size between a hand and the image's edge or the white put outside the page


def is_sv600(gray):
    """A spread on a black ground: every side of the image's frame is at least FRAME_DARK black. A flatbed scan has
    at least one side with no black at all (the book lies against the glass edge, the lid is white or grey)."""
    s = cv2.resize(gray, (400, max(1, round(400 * gray.shape[0] / gray.shape[1]))), interpolation=cv2.INTER_AREA)
    b = max(2, round(FRAME * min(s.shape)))
    return min(float((x < 40).mean()) for x in (s[:b], s[-b:], s[:, :b], s[:, -b:])) >= FRAME_DARK


def _bgr(im):
    return im if im.ndim == 3 else cv2.cvtColor(im, cv2.COLOR_GRAY2BGR)


def skin_mask(bgr):
    """Skin-coloured pixels (YCrCb), small specks opened away. A grey image has none."""
    ycc = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb)
    v = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)[..., 2]
    m = (ycc[..., 1] > 140) & (ycc[..., 1] < 180) & (ycc[..., 2] > 85) & (ycc[..., 2] < 130) & (v > 60)
    return cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)) > 0


def _book(small):
    """On a 1/SC image (colour): (book, skin, v): the open book (the largest bright region; a hand holding a page
    counts as page here), the skin, and the brightness."""
    v = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)[..., 2]
    skin = skin_mask(small)
    n, lab, st, _ = cv2.connectedComponentsWithStats((((v > 110) & ~skin) | skin).astype(np.uint8))
    book = lab == 1 + int(np.argmax(st[1:, 4]))
    # the book's holes are book (dark print on a cover, a photograph)
    ff = np.pad(book.astype(np.uint8), 1)
    cv2.floodFill(ff, None, (0, 0), 2)
    return ff[1:-1, 1:-1] != 2, skin, v


def outline(im, hidden=False):
    """On the 1/SC image: (top, bottom, fold): the top sheet's top and bottom edge per column (NaN off the book) and
    the fold's column; with hidden, also a per-column flag: the bottom edge lies on a hand (where it is unknown)."""
    small = cv2.resize(_bgr(im), (im.shape[1] // SC, im.shape[0] // SC), interpolation=cv2.INTER_AREA)
    book, skin, v = _book(small)
    w = book.shape[1]
    top, bot = np.full(w, np.nan), np.full(w, np.nan)
    vv = cv2.GaussianBlur(v.astype(np.float32), (1, 5), 0)
    cols = np.nonzero(book.any(0))[0]
    shaded = cv2.dilate(skin.any(0).astype(np.uint8)[None, :], np.ones((1, 2 * SHADE_COLS + 1), np.uint8))[0] > 0
    for x in cols:
        ys = np.nonzero(book[:, x])[0]
        a, z = ys[0], ys[-1]
        top[x], bot[x] = a, z
        if z - a < 20:
            continue
        col = vv[a:z + 1, x]
        # the top sheet's edge: the first and last run of 6 bright rows (48 px of blank margin); a hand over the
        # edge counts as bright (the page goes on under it)
        # bright against each half of the column on its own: a hand's shadow darkens one end of the page (2023
        # index p. 7: the lower right under the fingers, 170 against 210 above, and the page was cut there)
        half = len(col) // 2
        sk = skin[a:z + 1, x]
        whole = np.percentile(col, 80)
        if shaded[x]:
            up = (col >= .85 * min(whole, np.percentile(col[:half + 1], 80))) | sk
            lo = (col >= .85 * min(whole, np.percentile(col[half:], 80))) | sk
        else:                                   # elsewhere the stack of page edges is not to pass for page
            up = lo = (col >= .85 * whole) | sk
        i = np.nonzero(np.convolve(up.astype(int), np.ones(6, int), "valid") == 6)[0]
        j = np.nonzero(np.convolve(lo.astype(int), np.ones(6, int), "valid") == 6)[0]
        if len(i) and len(j):
            top[x], bot[x] = a + i[0], a + j[-1] + 5
    x0, x1 = cols[0], cols[-1]
    d = max(3, (x1 - x0) // 40)
    best, fold = -1.0, (x0 + x1) // 2
    for x in range(int(x0 + .3 * (x1 - x0)), int(x0 + .7 * (x1 - x0))):
        if np.isfinite(bot[[x - d, x, x + d]]).all():
            c = abs(bot[x] - (bot[x - d] + bot[x + d]) / 2)   # the cusp of the bottom edge
            if c > best:
                best, fold = c, x
    if not hidden:
        return top, bot, fold
    # on a hand: skin at the edge or just below it (the finger's shadow lies between the page and the skin: 2023
    # index p. 7, where the page was cut at the thumb and its outer column of numbers with it)
    near = cv2.dilate(skin.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    below = HID_BELOW
    hid = np.array([np.isfinite(b) and near[min(int(b), near.shape[0] - 1):int(b) + below, x].any()
                    for x, b in enumerate(bot)])
    return top, bot, fold, hid


def crease(gray, cusp, top, bot, win=400, near=120):
    """The crease at the fold: a long thin dark line within `near` px of the cusp (full px; top, bot: outline's
    edges). Returns (x_min, x_max) of the line over the page's height (it may slant: 25 px in 900 rows on 2023
    152-153), or None. Looked for in 10 bands of the page's height: the column darker than the paper 8 px beside it,
    along at least an eighth of the height. A rule near the fold (a frame round an advert, 2023 front matter) lies
    further from the cusp. On the 22 sample spreads the cusp alone missed the crease by up to 80 px and the pages'
    print starts 50-100 px past it."""
    x0, x1 = max(0, cusp - win), min(gray.shape[1], cusp + win)
    c = min(len(top) - 1, cusp // SC)
    if not (np.isfinite(top[c]) and np.isfinite(bot[c])):
        return None
    ya, yb = int(top[c] * SC), int(bot[c] * SC)
    ya, yb = ya + (yb - ya) // 10, yb - (yb - ya) // 10
    if yb - ya < 200:
        return None
    g = cv2.resize(gray[ya:yb, x0:x1], ((x1 - x0) // 2, (yb - ya) // 2), interpolation=cv2.INTER_AREA).astype(np.float32)
    r = cv2.blur(g, (1, 15))
    resp = cv2.dilate(r, np.ones((1, 9), np.uint8)) - r
    h = resp.shape[0]
    keep = cv2.morphologyEx(cv2.dilate(resp, np.ones((1, 11), np.uint8)), cv2.MORPH_OPEN,
                            np.ones((max(15, h // 8), 1), np.uint8))   # long, slant allowed
    resp = np.minimum(resp, keep)
    pos, ys = [], []
    for i in range(10):
        prof = resp[i * h // 10:(i + 1) * h // 10].mean(0)
        k = int(np.argmax(prof))
        if prof[k] >= 12:
            pos.append(x0 + 2 * k)
            ys.append(ya + (2 * i + 1) * h // 10)
    return _line(pos, ys, cusp, near)


def _line(pos, ys, cusp, near):
    """The crease from its place in the bands: (x_min, x_max, a, b), x = a y + b in full px, or None."""
    if len(pos) < 6:
        return None
    pos, ys = np.array(pos, float), np.array(ys, float)
    ok = np.abs(pos - np.median(pos)) <= 60
    pos, ys = pos[ok], ys[ok]
    if len(pos) < 6 or abs(np.median(pos) - cusp) > near:
        return None
    a, b = np.polyfit(ys, pos, 1)
    return int(pos.min()), int(pos.max()), float(a), float(b)


def colour_crease(bgr, cusp, top, bot, win=400, near=120, step=8.0):
    """The fold where no crease line shows but the two pages differ in colour (2023 front matter: a yellow advert
    page beside a white index page; the cusp lay 60 px into the white page, and its first column went onto the
    yellow one): a long step in the yellow-blue axis (Lab b) within `near` px of the cusp, in at least 6 of 10 bands
    of the page's height, all the same way. Returns (x_min, x_max, a, b) like crease, or None."""
    x0, x1 = max(0, cusp - win), min(bgr.shape[1], cusp + win)
    c = min(len(top) - 1, cusp // SC)
    if bgr.ndim != 3 or not (np.isfinite(top[c]) and np.isfinite(bot[c])):
        return None
    ya, yb = int(top[c] * SC), int(bot[c] * SC)
    ya, yb = ya + (yb - ya) // 10, yb - (yb - ya) // 10
    if yb - ya < 200:
        return None
    small = cv2.resize(bgr[ya:yb, x0:x1], ((x1 - x0) // 2, (yb - ya) // 2), interpolation=cv2.INTER_AREA)
    b = cv2.blur(cv2.cvtColor(small, cv2.COLOR_BGR2LAB)[:, :, 2].astype(np.float32), (3, 15))
    d = np.zeros_like(b)
    d[:, 4:-4] = b[:, 8:] - b[:, :-8]                     # b 8 px (16 full) right minus left
    h = d.shape[0]
    lo, hi = max(0, (cusp - near - x0) // 2), (cusp + near - x0) // 2    # a frame round an advert lies farther out
    pos, ys, sign = [], [], []
    for i in range(10):
        prof = d[i * h // 10:(i + 1) * h // 10, lo:hi].mean(0)
        k = int(np.argmax(np.abs(prof)))
        if abs(prof[k]) >= step:
            pos.append(x0 + 2 * (lo + k))
            ys.append(ya + (2 * i + 1) * h // 10)
            sign.append(np.sign(prof[k]))
    if len(pos) < 6 or abs(sum(sign)) < len(sign) - 1:
        return None
    return _line(pos, ys, cusp, near)


def _median(e, k=7):
    f = e.copy()
    for x in range(len(e)):
        w = e[max(0, x - k // 2):x + k // 2 + 1]
        w = w[np.isfinite(w)]
        f[x] = np.median(w) if len(w) else np.nan
    return f


def page_cols(top, bot, start, side, hid=None, jump=3.0):
    """The columns of the top sheet on one side: from the fold outward until the bottom edge steps off the course of
    the last 8 columns by more than `jump` (1/SC px): the stack of page edges at the outer side (its height shrinks
    smoothly toward the outside on its own, seen from above, so the height is no sign). The top edge is no sign
    either: a thumb index tab at the outer edge (2023's 人名索引, 本省) breaks it while the page goes on, and before
    (top or bottom) 18 of 22 sample pages on the right lost 2-11 mm of their outer side, tab and all. A bottom edge
    on a hand (hid) is passed over: the page goes on under the fingers (2023 index p. 6-7)."""
    top, bot = _median(top), _median(bot)
    hid = np.zeros(len(bot), bool) if hid is None else hid
    xs = np.arange(start, len(top)) if side == "R" else np.arange(start, -1, -1)
    out = []
    for x in xs:
        if not (np.isfinite(top[x]) and np.isfinite(bot[x])):
            if len(out) > 40:
                break
            continue
        if hid[x]:
            out.append(x)
            continue
        seen = [c for c in out if not hid[c]]
        if len(seen) > 40:
            q = np.array(seen[-8:])
            if abs(bot[x] - np.polyval(np.polyfit(q, bot[q], 1), x)) > jump:
                break
        out.append(x)
    # columns past the last seen bottom edge, all on a hand: the page goes on there only while its top edge keeps
    # its course (a hand holding the outer edge runs on to the image's edge: 2023 p. 54)
    seen = [c for c in out if not hid[c]]
    if seen and out and out[-1] != seen[-1]:
        q = np.array(seen[-8:])
        keep = out[:out.index(seen[-1]) + 1]
        for x in out[len(keep):]:
            if not np.isfinite(top[x]) or abs(top[x] - np.polyval(np.polyfit(q, top[q], 1), x)) > 2 * jump:
                break
            keep.append(x)
        out = keep
    return np.sort(np.array(out, int))


def _fit(e, xs, deg=4):
    """A robust polynomial through the edge (points off the fit dropped, three times)."""
    ok = np.isfinite(e[xs])
    x, y = xs[ok], e[xs][ok]
    p = np.polyfit(x, y, deg)
    for _ in range(3):
        r = np.abs(np.polyval(p, x) - y)
        keep = r <= max(2.0, 2.5 * np.median(r))
        p = np.polyfit(x[keep], y[keep], deg)
    return p


def geometry(im):
    """The two pages of a spread: {"L": g, "R": g}, g = dict(a, b, top, bottom, h): the page's columns a..b-1 and
    its edges (polynomials in x) on the 1/SC image, and the straightened page's height in full pixels. None when
    a side has too few columns to be a page."""
    top, bot, fold, hid = outline(im, hidden=True)
    gray = im if im.ndim == 2 else cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    cr = crease(gray, fold * SC, top, bot)
    if cr is None and im.ndim == 3:
        cr = colour_crease(im, fold * SC, top, bot)
    if cr:          # each page reaches the crease's far end; rectify whitens past the line (a slanted crease left a
                    # strip of the other page and its first glyphs on one page: 2023 front matter, 66 px)
        start = dict(L=-(-cr[1] // SC), R=cr[0] // SC)
    else:           # the cusp, FOLD_GAP columns off
        start = dict(L=fold - FOLD_GAP, R=fold + FOLD_GAP)
    out = {}
    for side in "LR":
        xs = page_cols(top, bot, start[side], side, hid)
        if len(xs) < 50:
            return None
        inset = max(2, len(xs) // 60)
        inner = xs[inset:-inset]
        pt, pb = _fit(top, inner), _fit(bot, inner[~hid[inner]])
        x = np.arange(xs[0], xs[-1] + 1)
        h = int(np.median(np.polyval(pb, x) - np.polyval(pt, x)) * SC)
        out[side] = dict(a=int(xs[0]), b=int(xs[-1]) + 1, top=[float(v) for v in pt], bottom=[float(v) for v in pb],
                         h=h)
        out[side].update(_corners(top, bot, hid, pt, pb, x, side))
        if cr:
            out[side]["crease"] = [round(cr[2], 6), round(cr[3], 2)]
    return out


def _corners(top, bot, hid, pt, pb, x, side):
    """The page's corners at the spine: the top and bottom edges turn in toward the fold (the cusp), inside the
    fitted edges, and the straightened page kept a grey and black sliver there (the curled edge of the page and the
    ground beyond it; 2023 p. 20, 22, 28, 30, right pages, up to 130 px tall). Per column within SPINE_CUT of the
    spine: how far (1/SC px) the edge as seen lies inside the fit; rectify whitens beyond it. A hand's columns and
    columns farther from the spine are left alone (a finger's shadow also dips the edge)."""
    st, sb = _median(top, 3), _median(bot, 3)
    n = min(SPINE_CUT, len(x))
    cols = x[:n] if side == "R" else x[::-1][:n]
    ct, cb = [], []
    for c in cols:
        ok = np.isfinite(st[c]) and np.isfinite(sb[c]) and not hid[c]
        ct.append(round(min(CUT_MAX, max(0.0, float(st[c] - np.polyval(pt, c)))), 1) if ok else 0.0)
        cb.append(round(min(CUT_MAX, max(0.0, float(np.polyval(pb, c) - sb[c]))), 1) if ok else 0.0)
    # only the run from the spine inward that turns in: past the first column back on the fit, nothing
    for e in (ct, cb):
        for i, v in enumerate(e):
            if v < CUT_MIN:
                e[i:] = [0.0] * (len(e) - i)
                break
    return dict(cut_top=ct, cut_bottom=cb, spine="left" if side == "R" else "right")


def rectify(img, g, s=1.0, border=0):
    """One page of the spread (img: grey or colour, s: its pixels per analysed pixel), straightened between its
    edges. Geometric only."""
    k = SC * s
    xs = np.arange(round(g["a"] * k), round(g["b"] * k), dtype=np.float32)
    ts, bs = np.polyval(g["top"], xs / k) * k, np.polyval(g["bottom"], xs / k) * k
    h = round(g["h"] * s)
    v = np.arange(h, dtype=np.float32)[:, None] / max(1, h - 1)
    mapy = (ts[None, :] + v * (bs - ts)[None, :]).astype(np.float32)
    mapx = np.repeat(xs[None, :], h, 0)
    bv = (border,) * 3 if img.ndim == 3 else border
    out = cv2.remap(img, mapx, mapy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=bv)
    # the ground (black, around the book) becomes `border`: the fitted edges pass a little outside a page's rounded
    # corner, and the ground comes in there. Only near the page's edges (GROUND_BAND) and only where black: a thumb
    # index tab at the outer edge (grey, or black with white letters) is not part of the bright book, and was
    # whitened whole when every non-book pixel was ground
    small = cv2.resize(_bgr(img), (img.shape[1] // SC, img.shape[0] // SC), interpolation=cv2.INTER_AREA)
    book, _, val = _book(small)
    ground = (~book & (val < GROUND_DARK)).astype(np.float32)
    ground = cv2.remap(cv2.resize(ground, (img.shape[1], img.shape[0]), interpolation=cv2.INTER_LINEAR),
                       mapx, mapy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=1) > .5
    b = max(1, round(GROUND_BAND * s))
    near = np.zeros(ground.shape, bool)
    near[:b], near[-b:], near[:, :b], near[:, -b:] = True, True, True, True
    out[ground & near] = border
    # past the crease (geometry: the line x = a y + b in the scan), CREASE_GAP px of the crease itself with it
    if g.get("crease"):
        a, b = g["crease"]
        xc = a * mapy + b * s                                   # the scan at s: x s = a (y s) + b s
        gap = CREASE_GAP * s
        past = (mapx > xc - gap) if g.get("spine") == "right" else (mapx < xc + gap)
        out[past] = border
    # the corners at the spine, beyond the edges as seen (geometry: _corners)
    for key, sign in (("cut_top", 1), ("cut_bottom", -1)):
        cut = g.get(key)
        if not cut or not any(cut):
            continue
        c = np.array(cut, np.float32)
        ci = np.arange(len(c), dtype=np.float32)
        col = xs / k - g["a"] if g.get("spine") == "left" else (g["b"] - 1) - xs / k
        d = np.interp(col, ci, c, right=0.0) * k                  # px of the scan inside the fit, per column
        edge = (ts + d) if sign > 0 else (bs - d)
        beyond = (mapy < edge[None, :]) if sign > 0 else (mapy > edge[None, :])
        beyond &= (d > 0)[None, :]
        out[beyond] = border
    if g.get("press"):
        out = unpress(out, g["press"], s, border)
    return out


def press(gray, mask, scale=1.0):
    """The page pressed down by a finger (gray: a straightened page, the hand white; mask: the hand; scale: px per
    600 dpi px): the rows of print beside the finger rise toward it (2023 samples: in the 800 px beside the
    fingertip, rows within 1200 px of the finger's height rise .15-.31 glyph per 1000 px, up to 1.5 on 54_L; rows
    farther away and the other page of the spread ~0). Measured per row: a line through its glyphs PRESS_BAND to 2
    PRESS_BAND from the fingertip, and the offset of its glyphs nearer than that from the line. Returns the vertical
    shift on a grid (dict(step, x0, y0, dy): input y = output y + dy, in px of `gray`), or None (no hand from the
    side, too few rows, or less than PRESS_MIN glyph anywhere)."""
    from .rows import page_rows
    if mask is None:
        return None
    h, w = gray.shape
    ys, xs = np.nonzero(mask)
    left, right = xs.min() == 0, xs.max() == w - 1
    if left == right:
        return None                                       # a hand from the top or bottom, or across the page
    band = PRESS_BAND * scale
    tip = xs.max() if left else xs.min()
    ch, rows = page_rows(gray)
    if not ch:
        return None
    xb = tip + band if left else tip - band               # where the bend ends
    ky, ks = [], []                                       # per row beside the finger: its height and its slope
    for r in rows:
        G = np.array(r["glyphs"], float)
        G = G[(G[:, 3] - G[:, 1]) >= .8 * ch]
        mx, my = (G[:, 0] + G[:, 2]) / 2, (G[:, 1] + G[:, 3]) / 2
        near = (mx - tip >= 0) & (mx < xb) if left else (mx <= tip) & (mx > xb)
        if near.sum() < 3 or np.ptp(mx[near]) < band * 3 / 8:
            continue
        ky.append(float(np.median(my[near]))); ks.append(float(np.polyfit(mx[near], my[near], 1)[0]))
    ky, kk = np.array(ky), np.array(ks)
    if len(kk) < PRESS_ROWS:
        return None
    # rows of print are level: the slope left beside the finger is the bend (rows well above and below it were
    # bent too on some pages: the hand lifts the outer side, 54_L, or the rows fan out toward the page's corners,
    # 2023 p. 8). Shown by the rows together, not the scatter of a few: mean over its standard error, and the size
    # at the fingertip (pages with no visible bend scatter by .1-.2 glyph)
    t = abs(kk.mean()) / (kk.std(ddof=1) / np.sqrt(len(kk)) + 1e-9)
    if t < PRESS_T and np.abs(kk).max() * band < 2 * PRESS_SIZE * ch:
        return None
    step = max(8, round(32 * scale))
    x0 = 0 if left else max(0, int(tip - band))
    x1 = min(w, int(tip + band)) if left else w
    gx = np.arange(x0, x1 + step, step, dtype=float)
    gy = np.arange(0, h + step, step, dtype=float)
    wy = np.exp(-.5 * ((gy[:, None] - ky[None, :]) / (3.0 * ch)) ** 2)
    k = (wy * kk[None, :]).sum(1) / (wy.sum(1) + PRESS_PRIOR)            # rows far from any measured: 0
    u = np.clip(gx - xb, None, 0) if left else np.clip(gx - xb, 0, None)  # 0 from where the bend ends
    dy = k[:, None] * u[None, :]
    if np.abs(dy).max() < PRESS_MIN * ch:
        return None
    dy = np.clip(dy, -1.5 * ch, 1.5 * ch)
    return dict(step=int(step), x0=int(x0), y0=0, dy=[[round(float(v), 1) for v in r] for r in dy])


def unpress(img, f, s=1.0, border=255):
    """The rows beside a finger put back on their course (press): a smooth vertical shift, geometric only."""
    dy = np.array(f["dy"], np.float32) * s
    h, w = img.shape[:2]
    step = f["step"] * s
    gh, gw = dy.shape
    x0 = f["x0"] * s
    # the grid's points lie at x0 + i step, i step: resize so that pixel centres match
    full = cv2.resize(dy, (max(1, round(gw * step)), max(1, round(gh * step))), interpolation=cv2.INTER_LINEAR)
    field = np.zeros((h, w), np.float32)
    a, b = int(round(x0)), min(w, int(round(x0)) + full.shape[1])
    field[:, a:b] = full[:h, :b - a] if full.shape[0] >= h else np.pad(full, ((0, h - full.shape[0]), (0, 0)), "edge")[:, :b - a]
    mapx, mapy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    bv = (border,) * 3 if img.ndim == 3 else border
    return cv2.remap(img, mapx, mapy + field, cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=bv)


def hand(bgr, scale=1.0):
    """The hand on a page (colour; scale: its pixels per 600 dpi pixel): (mask, clearance), mask over the hand and
    its shadow rim, clearance the gap in px between the hand and the nearest print (0: on the print). (None, None)
    when there is no hand (or the page is grey)."""
    from .illum import flatten
    if bgr.ndim != 3:
        return None, None
    h, w = bgr.shape[:2]
    q = cv2.resize(bgr, (max(1, w // 4), max(1, h // 4)), interpolation=cv2.INTER_AREA)
    s = skin_mask(q).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(s)
    # outside the page: the image's edge and the pure white the straightening puts beyond the page's edges, joined to
    # it (on the cut page a finger can stop a few px short of the image's edge, at that white)
    ff = np.pad((q.min(2) >= 250).astype(np.uint8), 1, constant_values=1)
    cv2.floodFill(ff, None, (0, 0), 2)
    outside = cv2.dilate((ff[1:-1, 1:-1] == 2).astype(np.uint8), np.ones((3, 3), np.uint8), iterations=OUT_GAP)
    outside[:OUT_GAP], outside[-OUT_GAP:], outside[:, :OUT_GAP], outside[:, -OUT_GAP:] = 1, 1, 1, 1
    at_edge = np.zeros(n, bool)
    at_edge[np.unique(lab[outside > 0])] = True
    keep = np.zeros_like(s)
    for i in range(1, n):
        if st[i, 4] >= HAND_MIN * scale * scale and at_edge[i]:   # a hand comes in from outside the page
            keep[lab == i] = 1
    if not keep.any():
        return None, None
    ff = np.pad(keep, 1)
    cv2.floodFill(ff, None, (0, 0), 2)                        # holes (highlights on a nail) are hand too
    skin = cv2.resize((ff[1:-1, 1:-1] != 2).astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST) > 0
    g = np.where(skin, 255, cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)).astype(np.uint8)
    ink = (flatten(g) < 110).astype(np.uint8)
    dist_skin = cv2.distanceTransform((~skin).astype(np.uint8), cv2.DIST_L2, 5)
    rim = RIM * scale
    # print: dark marks that reach past the rim (the finger's own dark edge stays inside it), not touching the image's
    # edge (the dark band of the page's edge where the straightening reaches the ground)
    n, lab, st, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    far = np.zeros(n, bool)
    far[np.unique(lab[(dist_skin > rim) & (ink > 0)])] = True
    far[0] = False
    far &= ~((st[:, 0] == 0) | (st[:, 1] == 0) | (st[:, 0] + st[:, 2] >= w) | (st[:, 1] + st[:, 3] >= h))
    printed = far[lab]
    clearance = float(dist_skin[printed].min()) if printed.any() else float("inf")
    if printed.any() and _past_print(skin, printed, dist_skin > rim, round(3 * rim), REACH_INK * scale * scale):
        clearance = 0.0                                       # glyphs under the hand are hidden: no gap to measure
    dist_ink = cv2.distanceTransform((~printed).astype(np.uint8), cv2.DIST_L2, 5)
    return skin | ((dist_skin <= rim) & (dist_skin < dist_ink / 2)), clearance


def _past_print(skin, printed, far_px, band, need):
    """Does the hand reach past where the print beside it begins? Seen from the side the hand comes in from, the
    print within `band` px of the hand's span (rows for a hand from the left or right, columns from the top or
    bottom) and outside the finger's rim (far_px): `need` px of it or more shallower than the fingertip means the
    rows go on under the hand, over glyphs it hides (their neighbours are only a line's gap away, as close as a finger
    in the margin can be: 13 px on the 2023 sample). Specks of the finger's shadow stay under `need`."""
    h, w = skin.shape
    ys, xs = np.nonzero(skin)
    py, px = np.nonzero(printed & far_px)
    for axis, lo, hi in ((1, xs.min() == 0, xs.max() == w - 1), (0, ys.min() == 0, ys.max() == h - 1)):
        along, across = (xs, ys) if axis == 1 else (ys, xs)
        p_along, p_across = (px, py) if axis == 1 else (py, px)
        near = (p_across >= across.min() - band) & (p_across <= across.max() + band)
        if lo and int((near & (p_along < along.max())).sum()) >= need:
            return True
        if hi and int((near & (p_along > along.min())).sum()) >= need:
            return True
    return False


def without_hand(bgr, mask):
    """The page with the hand in the colour of the paper around it: for measuring the page's brightness only (a
    dark hand would be taken for shadow and the paper next to it brightened). The output puts white there."""
    ring = cv2.dilate(mask.astype(np.uint8), np.ones((61, 61), np.uint8)).astype(bool) & ~mask
    out = bgr.copy()
    if ring.any():
        out[mask] = np.median(bgr[ring], axis=0).astype(np.uint8)
    return out
