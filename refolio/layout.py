"""From scans to pages: split spreads, straighten and trim each page, and place it on a standard paper size.

Two passes so that a book reads as one book:
  1. analyse (per scan, in workers): spread or single page, the split (gutter.find_split), the skew of each half,
     the paper's extent (illum.page_box: trims the scanner ground; never past ink) and the text block (margins.text_box).
  2. plan (whole book, here): one paper size and one scale for the book, and for each side (left / right pages) the
     text block at the same place on every page (the idea of fixing margins per book, not per page). A page whose
     text block sits far from the others (a chapter title, a figure) is centred instead of being pulled.
Rendering (book._one) repeats the same geometric steps on the full image; brightness (illum.clean / view) comes
after. Only geometry and the smooth per-pixel gain touch the pixels: glyph shapes do not change.
"""
import cv2
import numpy as np

from . import dewarp as dw
from .geometry import estimate_skew, rotate
from .gutter import consistent, find_split
from .illum import page_box
from .margins import page_number, text_box
from .metrics import char_height

MM = 25.4
# portrait (width, height) in mm, from the smallest up; `auto` takes the smallest the book's pages fit in
SIZES = {"a6": (105, 148), "b6": (128, 182), "a5": (148, 210), "b5": (182, 257), "a4": (210, 297),
         "b4": (257, 364), "a3": (297, 420), "letter": (215.9, 279.4)}
AUTO = ("a6", "b6", "a5", "b5", "a4", "b4", "a3")
SPREAD_ASPECT = 1.15      # wider than this (width / height) is taken as two pages side by side
ALIGN_LIMIT = .04         # a page whose text block is off the book's by more than this share of the paper is centred
SKEW_MIN = .05            # degrees; smaller skew is left alone
# dewarp a half of a spread when the curl is visible: lines move by 0.3 glyph heights or more, or glyphs near the
# spine are squeezed by 10% or more (test books, 2026-11-28: median 0.82 glyph heights in 2009, 0.44 in 2013, 0.26
# in 1971; on the images every dewarped page had straighter lines and wider glyphs near the spine, none got worse)
DEWARP_DY, DEWARP_STRETCH = .3, 1.1
# how glyphs squeezed near the spine are widened: the larger of the glyph estimate and the shadow estimate per
# column, at least half the shadow's amount (test book 2009 2026-11-28, glyph width within 2 glyph heights of the
# spine over the page's typical width, median: 0.46 scanned, 0.71 with the glyph estimate alone, 0.84 with this;
# 2013 0.96 / 1.01, no over-stretch; on the images the last glyphs at the spine got their width back)
DEWARP_METHOD = dict(method="both", k_min=.5)


def orient(im, rot):
    """Pixels as shown: PDF /Rotate turns the page clockwise."""
    k = (rot // 90) % 4
    return im if k == 0 else cv2.rotate(im, (None, cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_180,
                                             cv2.ROTATE_90_COUNTERCLOCKWISE)[k])


def is_spread(gray, sp, prior="spread"):
    """A scan wider than tall: two pages side by side, or one page turned sideways (a wide table)?
    Two page numbers, one per half, or a binding shadow say spread; one page number in the middle says one page.
    Otherwise the book decides (prior): a book scanned as spreads keeps a sideways scan as a spread, a book scanned
    page by page keeps it as one page. A shadow alone is not required: in the test books 2013 and 1967 the
    shadow is too faint to measure (15 of 22 and 2 of 17 scans, 2026-11-28)."""
    H, W = gray.shape
    left, right = page_number(gray[:, :sp.x]), page_number(gray[:, sp.x:])
    if left and right:
        return True
    whole = page_number(gray)
    if whole and abs(whole[0] - W / 2) < .05 * W:
        return False
    if sp.shadow_width / W > .02:
        return True
    return prior == "spread"


def _half(gray, part):
    """The half of the scan for part, straightened (as analysed)."""
    img = gray[:, part["x0"]:part["x1"]]
    if part["angle"]:
        img, _ = rotate(img, part["angle"])
    return img


def analyse(gray, split="auto", prior="spread", dewarp="auto"):
    """gray: one scan as shown (orient). Returns dict(w, h, spread, split, parts=[dict(side, x0, x1, angle, box,
    text)]): side "L"/"R" for the halves of a spread, "S" for a single page; box (x0, y0, x1, y1) is the paper in the
    straightened half; text the text block inside box (None on a page without text).
    split auto: a scan wider than tall is looked at by is_spread (prior: what most scans of the book are).
    dewarp auto|on|off: page curl near the spine (halves of a spread only; auto: when it is visible, DEWARP_*).
    A dewarped part carries dewarp=dict(dy, stretch, size) and its box and text are on the dewarped half."""
    H, W = gray.shape
    sp = find_split(gray) if split == "on" or (split == "auto" and W / H > SPREAD_ASPECT) else None
    if sp and split == "auto" and not is_spread(gray, sp, prior):
        sp = None
    halves = [("L", 0, sp.x, "right"), ("R", sp.x, W, "left")] if sp else [("S", 0, W, "none")]
    parts = []
    for side, x0, x1, spine in halves:
        img = gray[:, x0:x1]
        a = estimate_skew(img)
        if abs(a) < SKEW_MIN:
            a = 0.0
        else:
            img, _ = rotate(img, a)
        b0 = page_box(img, spine)
        warp = None
        if side != "S" and dewarp != "off":
            out, mx, _my, info = dw.dewarp(img, spine, **DEWARP_METHOD)
            dy = info["dy_max"] / max(1.0, info["char_px"])
            if mx is not None and (dewarp == "on" or dy >= DEWARP_DY or info["stretch_max"] >= DEWARP_STRETCH):
                # lines are moved only where they visibly bend: on a page dewarped for its squeezed glyphs alone,
                # the line field's fit errors moved each name up or down on its own (test book 2013 180, 2026-11-29:
                # bend 0.24 glyph heights, straight lines in the scan came out wavy)
                vertical = dewarp == "on" or dy >= DEWARP_DY
                if not vertical:
                    out, mx, _my, info = dw.dewarp(img, spine, vertical=False, **DEWARP_METHOD)
                warp = dict(dy=round(dy, 3), stretch=round(info["stretch_max"], 3), size=[out.shape[1], out.shape[0]],
                            vertical=vertical)
                img = out
        b = page_box(img, spine)
        tb = text_box(img[b[1]:b[3], b[0]:b[2]], outer={"right": "left", "left": "right"}.get(spine))
        parts.append(dict(side=side, x0=int(x0), x1=int(x1), angle=round(a, 3), box=[int(v) for v in b], text=tb,
                          dewarp=warp, paper=[int(b0[2] - b0[0]), int(b0[3] - b0[1])]))
    return dict(w=W, h=H, spread=bool(sp), split=sp.to_dict() if sp else None, parts=parts)


def choose_size(papers_mm, size="auto"):
    """papers_mm: [(w, h)] of the trimmed pages. Returns (name, (w, h) mm, scale): auto = the smallest standard
    size the median page fits in at 1:1 (scale 1, or < 1 for a page larger than A3); a named size = that size and
    the scale that fits the median page into it (a B6 book on A4 is enlarged)."""
    pw, ph = np.median(np.array(papers_mm, float), axis=0) if papers_mm else (210, 297)
    land = pw > ph
    fit = lambda s: (s[1], s[0]) if land else s                         # noqa: E731
    if size == "auto":
        for name in AUTO:
            sw, sh = fit(SIZES[name])
            if pw <= sw * 1.01 and ph <= sh * 1.01:
                return name, (sw, sh), 1.0
        name = AUTO[-1]
    else:
        name = size.lower()
    sw, sh = fit(SIZES[name])
    return name, (sw, sh), float(min(sw / pw, sh / ph))


def plan(analyses, dpis, size="auto", dpi_cap=400, binding="left"):
    """analyses: [analyse(...)] per scan; dpis: the scan resolution of each. Returns (pages, info) where pages is
    the output in reading order: dict(scan (0-based), part (index into parts), r (output px per scan px),
    pos (x, y) of the paper's top-left in output px, canvas (w, h) px, page_pt (w, h)); info: size name, mm, dpi,
    and the scans whose split is out of line with its neighbours (to look at; nothing moves automatically)."""
    parts = [(i, k, p) for i, a in enumerate(analyses) for k, p in enumerate(a["parts"])]
    paper = [((p["box"][2] - p["box"][0]) / dpis[i] * MM, (p["box"][3] - p["box"][1]) / dpis[i] * MM)
             for i, _, p in parts]
    # the paper size is chosen on the pages as scanned: dewarp widens the spine side (test book 2013: A5 became B5)
    scanned = [(p.get("paper", (p["box"][2] - p["box"][0], 0))[0] / dpis[i] * MM, paper[j][1])
               for j, (i, _, p) in enumerate(parts)]
    name, (sw, sh), f = choose_size(scanned, size)
    out_dpi = float(min(dpi_cap, np.median(dpis) * f))
    cw, ch = round(sw / MM * out_dpi), round(sh / MM * out_dpi)
    # the book's text block per side, in mm on the page, from the top-left of the paper
    med = {}
    for side in {p["side"] for _, _, p in parts}:
        t = [((p["text"][0] + p["text"][2]) / 2 / dpis[i] * MM, p["text"][1] / dpis[i] * MM)
             for i, _, p in parts if p["side"] == side and p["text"]]
        pp = [paper[j] for j, (i, _, p) in enumerate(parts) if p["side"] == side]
        med[side] = (np.median(t, axis=0) if t else None, np.median(pp, axis=0))
    # halves of spreads, across: the paper's outer edge is not the book's (a copy's white surround stays inside the
    # page box: test books: left pages 35-45 mm of it, varying), so the paper is not centred. The spine is: the
    # book's text block (median width) goes in the middle of the paper, and each page's start of line (left edge;
    # right edge for right-bound books) where its distance from the spine says, snapped to the book's within
    # ALIGN_LIMIT (2026-11-29: the left pages had come out with the text up to the inner edge of the paper)
    e = 2 if binding == "right" else 0
    i_of = [i for i, _, _ in parts]

    def start(p, j):                                         # start of line from the spine, mm (signed)
        spine = 0 if p["side"] == "R" else paper[j][0]
        return p["text"][e] / dpis[i_of[j]] * MM - spine
    across = {}
    for side in ("L", "R"):
        js = [j for j, (_, _, p) in enumerate(parts) if p["side"] == side and p["text"]]
        if js:
            width = np.median([(parts[j][2]["text"][2] - parts[j][2]["text"][0]) / dpis[i_of[j]] * MM for j in js])
            across[side] = (np.median([start(parts[j][2], j) for j in js]), width)
    pages = []
    for j, (i, k, p) in enumerate(parts):
        mm = dpis[i] / MM                                    # scan px per mm
        pw, ph = paper[j]
        x, y = (sw - pw * f) / 2, (sh - ph * f) / 2          # centred
        tmed, pmed = med[p["side"]]
        if p["text"] is not None and tmed is not None:
            bx, by = (sw - pmed[0] * f) / 2, (sh - pmed[1] * f) / 2   # where the book's median page sits
            tx = bx + (tmed[0] - (p["text"][0] + p["text"][2]) / 2 / mm) * f
            ty = by + (tmed[1] - p["text"][1] / mm) * f
            if p["side"] in across:
                a0, width = across[p["side"]]
                d = start(p, j) - a0
                d = 0 if abs(d * f) <= ALIGN_LIMIT * sw else d
                edge = (sw - width * f) / 2 + (width * f if e == 2 else 0)     # the book's start of line
                x = edge + d * f - p["text"][e] / mm * f
            elif abs(tx - x) <= ALIGN_LIMIT * sw:
                x = tx
            if abs(ty - y) <= ALIGN_LIMIT * sh:
                y = ty
            # the text block stays on the paper
            x0, x1 = x + p["text"][0] / mm * f, x + p["text"][2] / mm * f
            y0, y1 = y + p["text"][1] / mm * f, y + p["text"][3] / mm * f
            x += max(0, -x0) - max(0, x1 - sw)
            y += max(0, -y0) - max(0, y1 - sh)
        r = out_dpi * f / dpis[i]
        if p["text"] is not None:
            # a text block wider (taller) than the paper, mostly after dewarp widened the spine side (test book 2013:
            # 22 left pages up to 4% too wide): that page is reduced to fit rather than cut
            tw, th = (p["text"][2] - p["text"][0]) / mm * f, (p["text"][3] - p["text"][1]) / mm * f
            q = min(1.0, .98 * sw / tw, .98 * sh / th)
            if q < 1:
                fq = f * q
                x = (sw - tw * q) / 2 - p["text"][0] / mm * fq             # the block centred across
                y = min(max(y + p["text"][1] / mm * (f - fq), .01 * sh - p["text"][1] / mm * fq),
                        .99 * sh - p["text"][3] / mm * fq)                   # its top kept where it was
                r *= q
        pages.append(dict(scan=i, part=k, side=p["side"], r=r, pos=(round(x / MM * out_dpi), round(y / MM * out_dpi)),
                          canvas=(cw, ch), page_pt=(sw / MM * 72, sh / MM * 72)))
    if binding == "right":                                   # right-bound books (vertical text): the right page first
        order = {"R": 0, "S": 0, "L": 1}
        pages.sort(key=lambda d: (d["scan"], order[d["side"]]))
    spreads = [(i, a["split"]["x"], a["w"]) for i, a in enumerate(analyses) if a["split"]]
    odd = [spreads[k][0] for k in consistent([s[1] for s in spreads], [s[2] for s in spreads])] if len(spreads) >= 4 else []
    info = dict(size=name, mm=[round(sw, 1), round(sh, 1)], dpi=round(out_dpi), scale=round(f, 3),
                spreads=sum(a["spread"] for a in analyses), split_check=[i + 1 for i in odd],
                dewarped=sum(1 for _, _, p in parts if p.get("dewarp")))
    return pages, info


def cut(img, part, s=1.0, white=255, base=None):
    """One page out of a scan as shown (img; s = its pixels per analysed pixel, > 1 after super-resolution):
    the half, straightened, dewarped (if analysed so), trimmed to the paper. Grey or colour.
    base: the grey scan as analysed, needed for a dewarped part (the curl is measured again on it, so the tables
    are the analysed ones; they are not carried between processes: 2 MB a page)."""
    x0, x1 = round(part["x0"] * s), round(part["x1"] * s)
    half = img[:, x0:x1]
    if part["angle"]:
        if half.ndim == 2:
            half, _ = rotate(half, part["angle"], white)
        else:
            h, w = half.shape[:2]
            M = cv2.getRotationMatrix2D((w / 2, h / 2), part["angle"], 1)
            half = cv2.warpAffine(half, M, (w, h), flags=cv2.INTER_CUBIC, borderValue=(white,) * 3)
    if part.get("dewarp"):
        spine = "right" if part["side"] == "L" else "left"
        _, mx, my, _ = dw.dewarp(_half(base, part), spine, vertical=part["dewarp"].get("vertical", True),
                                 **DEWARP_METHOD)
        half = dw.apply(half, mx, my, part["dewarp"]["size"], s)
    b = [round(v * s) for v in part["box"]]
    return half[b[1]:b[3], b[0]:b[2]]


def clear_ground(view_img, dark=110, min_share=.002):
    """White over the scanner ground left inside the trimmed page (after illum.view): where the page curls near
    the spine, the black ground shows as a wedge at the top or bottom that page_box cannot trim (it never cuts the
    spine side). Taken: dark areas that survive an opening wider than any stroke (so no glyph is part of them),
    touch the page's edge, and are large. Glyph pixels are never changed. Returns the image (a copy if changed)."""
    g = view_img if view_img.ndim == 2 else cv2.cvtColor(view_img, cv2.COLOR_BGR2GRAY)
    h, w = g.shape
    k = max(9, round(min(h, w) / 70)) | 1                    # 400 dpi A5: 31 px, wider than any stroke
    solid = cv2.morphologyEx((g < dark).astype(np.uint8), cv2.MORPH_OPEN, np.ones((k, k), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(solid, connectivity=8)
    keep = np.zeros(n, bool)
    for i in range(1, n):
        x, y, bw, bh, area = st[i]
        # touching the edge, or starting within 3% of the top / bottom: where the page curls at the spine its
        # edge shows as a dark wedge with a strip of the (white) lid beyond it (test book 2009 4, 11-28)
        edge = x == 0 or y <= .03 * h or x + bw >= w or y + bh >= .97 * h
        keep[i] = edge and area >= min_share * h * w
    m = keep[lab]
    # the whole wedge: it tapers along the top or bottom edge, thinner than the opening toward its tip (test book 2009
    # 11, 11-28: a grey sliver ran a fifth of the width from the top corner), and is often too small for the rule
    # above. Taken: dark areas (not opened) in the top or bottom 15% of the page that either hold a part found
    # above, or start within 3% of the edge and run along it (wider than a tenth of the page, on average thinner than
    # two openings); a heading is made of separate glyphs, none of them that wide.
    # (Looked for in the bands alone: in the fold the wedge often runs on into the shadow's specks, test book 2009 9_R.)
    d = (g < dark).astype(np.uint8)
    band = np.zeros_like(d)
    b = int(.15 * h)
    band[:b], band[h - b:] = d[:b], d[h - b:]
    n, lab, st, _ = cv2.connectedComponentsWithStats(band, connectivity=8)
    seeded = np.zeros(n, bool)
    seeded[np.unique(lab[m])] = True
    for i in range(1, n):
        x, y, bw, bh, area = st[i]
        along = (y <= .03 * h or y + bh >= .97 * h) and bw >= w / 10 and area / bw <= 2 * k
        if seeded[i] or along:
            m |= lab == i
    if m.any():
        # its grey fringe and tip, lighter than `dark`: in the bands, grey pixels (< 250) joined to the wedge, grown
        # out from it up to four opening widths (8 steps of half an opening; a glyph's strokes, darker than `dark`, are never added); a few pixels
        # elsewhere
        grey = (g >= dark) & (g < 250)
        grey[b:h - b] = False
        ring = m & (band > 0)
        for _ in range(8):
            ring = ring | (cv2.dilate(ring.astype(np.uint8), np.ones((k, k), np.uint8)) > 0) & grey
        m = (cv2.dilate(m.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0) | ring
    # thin bars along the edge (the book's fore-edge, the ground's border): lines longer than a third of the side
    # that start within 1.5% of the left / right (top / bottom) edge. A column rule inside the text never does.
    for horiz in (False, True):
        ker = np.ones((1, w // 3), np.uint8) if horiz else np.ones((h // 3, 1), np.uint8)
        line = cv2.morphologyEx(d, cv2.MORPH_OPEN, ker)
        n, lab, st, _ = cv2.connectedComponentsWithStats(line, connectivity=8)
        near = round(.015 * (h if horiz else w))
        for i in range(1, n):
            x, y, bw, bh, _ = st[i]
            a0, a1, side = (y, y + bh, h) if horiz else (x, x + bw, w)
            if a0 <= near or a1 >= side - near:
                m |= lab == i
    if not m.any():
        return view_img
    out = view_img.copy()
    out[m] = 255
    return out


def clear_outer(view_img, part, s=1.0, dark=160, pad=.02):
    """White over the outer margin of a half of a spread, up to the text block (after illum.view). A copy of an
    open book shows the edges of the other pages beyond the outer edge of the page as grey stripes and broken
    lines (test books 2009 / 2013, 2026-11-29: on most left pages), and page_box leaves them in when they are
    not darker than the paper over a whole band. What is wiped: from the outer edge to `pad` (share of the width)
    short of the text block, and never past a glyph: a mark at least .6 glyph wide, or one that sits in a row with
    another that is not thin (a page number at the outer corner, "— 12 —"), stops it `pad` before itself. The stripes are pieces
    narrower than that, stacked one above another; a mark touching the page's edge (the dark corner where the page
    curls) is not a glyph either. Glyph pixels are never changed. Returns the image (a copy if
    changed)."""
    if part["side"] not in ("L", "R") or not part.get("text"):
        return view_img
    g = view_img if view_img.ndim == 2 else cv2.cvtColor(view_img, cv2.COLOR_BGR2GRAY)
    h, w = g.shape
    t = [round(v * s) for v in part["text"]]
    p = round(pad * w)
    left = part["side"] == "L"                                   # the outer side: left on a left page
    limit = t[0] - p if left else w - (t[2] + p)                 # width of the band from the outer edge
    if limit <= 0:
        return view_img
    q = 4 if w > 2000 else 1
    small = cv2.resize(g, (w // q, h // q), interpolation=cv2.INTER_AREA)
    m = small < dark
    ch = char_height(m) or max(8, h // q // 60)
    band = m[:, :limit // q] if left else m[:, (w - limit) // q:]
    n, _, st, _ = cv2.connectedComponentsWithStats(band.astype(np.uint8), connectivity=8)
    st = st[1:]
    st = st[(st[:, 3] >= .3 * ch) & (st[:, 3] <= 3 * ch)]       # specks and long lines are never glyphs
    wide = st[:, 2] >= .6 * ch
    cy = st[:, 1] + st[:, 3] / 2
    solid = st[:, 2] >= .3 * ch                                  # a digit; not a piece of a stripe
    row = np.array([((np.abs(cy - cy[i]) < .5 * ch) & (np.abs(st[:, 0] - st[i, 0]) > .2 * ch)
                     & (np.abs(st[:, 0] - st[i, 0]) < 2 * ch) & solid).any() for i in range(len(st))], bool)
    bw, bh = band.shape[1], band.shape[0]
    edge = (st[:, 1] <= 1) | (st[:, 1] + st[:, 3] >= bh - 1) | \
        ((st[:, 0] <= 1) if left else (st[:, 0] + st[:, 2] >= bw - 1))     # the dark corner of a curled page
    glyph = st[(wide | row) & ~edge]
    if len(glyph):
        reach = glyph[:, 0].min() if left else bw - (glyph[:, 0] + glyph[:, 2]).max()
        limit = min(limit, reach * q - p)
    if limit <= 0:
        return view_img
    out = view_img.copy()
    if left:
        out[:, :limit] = 255
    else:
        out[:, w - limit:] = 255
    return out


def put(crop, page, s=1.0, white=255):
    """The trimmed page (from cut, after the brightness steps) scaled and placed on the book's paper size."""
    r = page["r"] / s
    if abs(r - 1) > 1e-3:
        crop = cv2.resize(crop, (max(1, round(crop.shape[1] * r)), max(1, round(crop.shape[0] * r))),
                          interpolation=cv2.INTER_AREA if r < 1 else cv2.INTER_CUBIC)
    cw, ch = page["canvas"]
    out = np.full((ch, cw) + crop.shape[2:], white, np.uint8)
    px, py = page["pos"]
    sx0, sy0 = max(0, -px), max(0, -py)
    dx0, dy0 = max(0, px), max(0, py)
    w = min(crop.shape[1] - sx0, cw - dx0)
    h = min(crop.shape[0] - sy0, ch - dy0)
    if w > 0 and h > 0:
        out[dy0:dy0 + h, dx0:dx0 + w] = crop[sy0:sy0 + h, sx0:sx0 + w]
    return out
