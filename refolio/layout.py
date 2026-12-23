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
from .geometry import estimate_skew, rotate, straighten, straighten_matrix, vertical_lean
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
OVERHEAD_SIZES = ("a6", "a5", "a4", "a3")   # --size auto for a book scanned from above: the nearest of these
SPARSE = 60               # a text block found on fewer marks of glyph size does not place its page: the paper is
                          # centred (METI 2010 258_L, one name and a rule: 24 marks; the next fewest of 2009/2010/2019,
                          # 105)
SKEW_MIN = .05            # degrees; smaller skew is left alone
# dewarp a half of a spread when the curl is visible: lines move by 0.3 glyph heights or more, or glyphs near the
# spine are squeezed by 10% or more (test books, 2026-11-28: median 0.82 glyph heights in 2009, 0.44 in 2013, 0.26
# in 1971; on the images every dewarped page had straighter lines and wider glyphs near the spine, none got worse)
DEWARP_DY, DEWARP_STRETCH = .3, 1.1
DEWARP_DY_FAINT = .2      # the same on a faintly printed page (dewarp.faint), whose lines are measured with the pieces of
                          # a glyph joined
# how glyphs squeezed near the spine are widened: the larger of the glyph estimate and the shadow estimate per
# column, at least half the shadow's amount (test book 2009 2026-11-28, glyph width within 2 glyph heights of the
# spine over the page's typical width, median: 0.46 scanned, 0.71 with the glyph estimate alone, 0.84 with this;
# 2013 0.96 / 1.01, no over-stretch; on the images the last glyphs at the spine got their width back)
DEWARP_METHOD = dict(method="both", k_min=.5)
HAND_ON_PRINT = 2         # px: a hand this close to print (or on it) is reported (sv600.hand)
TAB_GREY = 230            # layout.tabs: below this (after view) is the tab's ground; its glyphs are white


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


def _side(img, part, s=1.0, white=255):
    """The scan's columns of part: a slice of the spread, or the page of an SV600 spread straightened between its
    edges (sv600.rectify; the ground beyond the page comes out white)."""
    if part.get("sv600"):
        from .sv600 import rectify
        return rectify(img, part["sv600"], s, border=white)
    return img[:, round(part["x0"] * s):round(part["x1"] * s)]


def _half(gray, part):
    """The half of the scan for part, straightened (as analysed)."""
    img = _side(gray, part)
    if part["angle"] or part.get("shear"):
        img, _ = straighten(img, part["angle"], part.get("shear", 0.0))
    return img


def analyse(gray, split="auto", prior="spread", dewarp="auto", side=None, deskew=True, margin=.03, bend=True,
            maps=False):
    """gray: one scan as shown (orient). Returns dict(w, h, spread, split, parts=[dict(side, x0, x1, angle, box,
    text)]): side "L"/"R" for the halves of a spread, "S" for a single page; box (x0, y0, x1, y1) is the paper in the
    straightened half; text the text block inside box (None on a page without text).
    split auto: a scan wider than tall is looked at by is_spread (prior: what most scans of the book are).
    dewarp auto|on|off: page curl near the spine (halves of a spread only; auto: when it is visible, DEWARP_*).
    A dewarped part carries dewarp=dict(dy, stretch, size) and its box and text are on the dewarped half.
    side "L"/"R"/"S": the image is one page already cut out of a spread (layout_images); never split.
    deskew False: the angle stays 0 (pages already straightened). margin: illum.page_box's.
    bend False: the dewarp only widens the glyphs at the spine, never moves lines up or down (layout_images in 0.1.4,
    when the line field's fit made straight lines wavy, METI 2019 92_L 企画係長; fixed in dewarp._vertical_field).
    maps: a dewarped part also carries the backward tables, dewarp["maps"] = (map_x, map_y) (about 2 MB; the caller
    stores them, so that cut need not measure the curl again)."""
    H, W = gray.shape
    if side:
        sp = None
        halves = [(side, 0, W, {"L": "right", "R": "left"}.get(side, "none"))]
    else:
        sp = find_split(gray) if split == "on" or (split == "auto" and W / H > SPREAD_ASPECT) else None
        if sp and split == "auto" and not is_spread(gray, sp, prior):
            sp = None
        halves = [("L", 0, sp.x, "right"), ("R", sp.x, W, "left")] if sp else [("S", 0, W, "none")]
    parts = []
    for side, x0, x1, spine in halves:
        img = gray[:, x0:x1]
        a = 0.0
        if deskew:                   # a long level rule, when there is one, says it better than the lines of print
            level = vertical_lean(cv2.transpose(img))            # (2019 index: lines 0.13-0.23 deg off the rules)
            a = float(np.degrees(np.arctan(level))) if level is not None else estimate_skew(img)
        if abs(a) < SKEW_MIN:
            a = 0.0
        sh = 0.0
        rot = None
        if deskew:
            rot = rotate(img, a)[0] if a else None
            lean = vertical_lean(img if rot is None else rot)
            if lean is not None and abs(lean) >= np.tan(np.radians(SKEW_MIN)):
                sh = -lean
        if a and not sh and rot is not None:
            img = rot                    # straighten(img, a, 0) is that same turn (straighten_matrix, shear 0)
        elif a or sh:
            img, _ = straighten(img, a, sh)
        b0 = b = page_box(img, spine, margin=margin)
        warp = None
        if side != "S" and dewarp != "off":
            # the tables only: the page is resampled once, and only when it is dewarped (dw.apply, the same pixels)
            _, mx, _my, info = dw.dewarp(img, spine, render=False, **DEWARP_METHOD)
            dy = info["dy_max"] / max(1.0, info["char_px"])
            least = DEWARP_DY_FAINT if info["faint"] else DEWARP_DY
            if mx is not None and (dewarp == "on" or dy >= least or info["stretch_max"] >= DEWARP_STRETCH):
                # lines are moved only where they visibly bend: on a page dewarped for its squeezed glyphs alone,
                # the line field's fit errors moved each name up or down on its own (test book 2013 180, 2026-11-29:
                # bend 0.24 glyph heights, straight lines in the scan came out wavy)
                vertical = bend and (dewarp == "on" or dy >= least)
                if not vertical:                 # the same tables as dewarp(vertical=False): not measured again
                    _my = dw.level(_my)
                out = dw.apply(img, mx, _my, (info["width_out"], img.shape[0]))
                warp = dict(dy=round(dy, 3), stretch=round(info["stretch_max"], 3), size=[out.shape[1], out.shape[0]],
                            vertical=vertical)
                if maps:
                    warp["maps"] = (mx, _my)
                img = out
                b = page_box(img, spine, margin=margin)
        tb, tn = text_box(img[b[1]:b[3], b[0]:b[2]], outer={"right": "left", "left": "right"}.get(spine), pieces=True)
        parts.append(dict(side=side, x0=int(x0), x1=int(x1), angle=round(a, 3), shear=round(sh, 5),
                          box=[int(v) for v in b], text=tb, text_n=tn,
                          dewarp=warp, paper=[int(b0[2] - b0[0]), int(b0[3] - b0[1])]))
    return dict(w=W, h=H, spread=bool(sp), split=sp.to_dict() if sp else None, parts=parts)


def analyse_sv600(im, dewarp="auto", margin=.03, maps=False):
    """An SV600 spread (sv600.is_sv600; im grey or colour, as shown): each page straightened between its edges
    (sv600.geometry), then analysed as a page cut out of a spread (analyse with side L / R). The part carries the
    straightening (sv600, with "press" when a finger bent the rows beside it: sv600.press) and, on a colour scan,
    the hand: dict(px, clearance) (clearance: px between the hand and
    the nearest print, 0 when on it) or None. None when the two pages are not found."""
    from . import sv600
    g = sv600.geometry(im)
    if g is None:
        return None
    gray = im if im.ndim == 2 else cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    parts = []
    for side in "LR":
        hand = None
        if im.ndim == 3:
            m, c = sv600.hand(sv600.rectify(im, g[side], border=255))
            if m is not None:
                hand = dict(px=int(m.sum()), clearance=round(min(c, 1e6), 1))
                # the rows beside a pressing finger bend: put back (sv600.press) before the page is analysed, so
                # the straightening, the curl and the placing all see the rows level
                page = sv600.rectify(gray, g[side], border=255)
                page[m] = 255
                f = sv600.press(page, m)
                if f:
                    g[side]["press"] = f
        a = analyse(sv600.rectify(gray, g[side], border=255), side=side, dewarp=dewarp, margin=margin, maps=maps)
        p = a["parts"][0]
        p["sv600"] = g[side]
        p["hand"] = hand
        parts.append(p)
    H, W = gray.shape
    return dict(w=W, h=H, spread=True, split=None, sv600=True, parts=parts)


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


def overhead_size(papers_mm):
    """--size auto for a book scanned from above: the A size (OVERHEAD_SIZES) nearest the median page's height, on a
    log scale. The book is held above the scanner's base, nearer the camera by a few cm, so its size is known only
    roughly (2023, a B6 book: pages measured 205-216 mm at the base's 600 dpi, 1.13-1.19 times its 182 mm); A sizes
    lie a factor 1.41 apart, so the nearest one is clear. A and B sizes share one aspect, and the curled page's width
    is foreshortened, so the shape does not tell A from B: a B book is put on the A size nearest it (B6 on A5)."""
    pw, ph = np.median(np.array(papers_mm, float), axis=0)
    k = 0 if pw > ph else 1
    return min(OVERHEAD_SIZES, key=lambda n: abs(np.log(ph / SIZES[n][k])))


def plan(analyses, dpis, size="auto", dpi_cap=400, binding="left"):
    """analyses: [analyse(...)] per scan; dpis: the scan resolution of each. Returns (pages, info) where pages is
    the output in reading order: dict(scan (0-based), part (index into parts), r (output px per scan px),
    pos (x, y) of the paper's top-left in output px, canvas (w, h) px, page_pt (w, h)); info: size name, mm, dpi,
    and the scans whose split is out of line with its neighbours (to look at; nothing moves automatically);
    overhead: scans taken as SV600 spreads; hand_check: output pages where a hand lies on the print."""
    parts = [(i, k, p) for i, a in enumerate(analyses) for k, p in enumerate(a["parts"])]
    paper = [((p["box"][2] - p["box"][0]) / dpis[i] * MM, (p["box"][3] - p["box"][1]) / dpis[i] * MM)
             for i, _, p in parts]
    # the paper size is chosen on the pages as scanned: dewarp widens the spine side (test book 2013: A5 became B5)
    scanned = [(p.get("paper", (p["box"][2] - p["box"][0], 0))[0] / dpis[i] * MM, paper[j][1])
               for j, (i, _, p) in enumerate(parts)]
    if size == "auto" and scanned and sum(bool(p.get("sv600")) for _, _, p in parts) * 2 > len(parts):
        size = overhead_size(scanned)
    name, (sw, sh), f = choose_size(scanned, size)
    out_dpi = float(min(dpi_cap, np.median(dpis) * f))
    cw, ch = round(sw / MM * out_dpi), round(sh / MM * out_dpi)
    # the book's text block per side, in mm on the page, from the top-left of the paper
    med = {}
    placed = lambda p: bool(p["text"]) and p.get("text_n", SPARSE) >= SPARSE       # noqa: E731
    for side in {p["side"] for _, _, p in parts}:
        t = [((p["text"][0] + p["text"][2]) / 2 / dpis[i] * MM, p["text"][1] / dpis[i] * MM)
             for i, _, p in parts if p["side"] == side and placed(p)]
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
        js = [j for j, (_, _, p) in enumerate(parts) if p["side"] == side and placed(p)]
        if js:
            width = np.median([(parts[j][2]["text"][2] - parts[j][2]["text"][0]) / dpis[i_of[j]] * MM for j in js])
            across[side] = (np.median([start(parts[j][2], j) for j in js]), width)
    pages = []
    for j, (i, k, p) in enumerate(parts):
        mm = dpis[i] / MM                                    # scan px per mm
        pw, ph = paper[j]
        x, y = (sw - pw * f) / 2, (sh - ph * f) / 2          # centred
        tmed, pmed = med[p["side"]]
        if placed(p) and tmed is not None:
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
        pos = (x / MM * out_dpi, y / MM * out_dpi)
        if p.get("ink"):
            r, pos = _keep_ink(p["ink"], r, pos, (cw, ch))
        pages.append(dict(scan=i, part=k, side=p["side"], r=r, pos=(round(pos[0]), round(pos[1])),
                          canvas=(cw, ch), page_pt=(sw / MM * 72, sh / MM * 72)))
    if binding == "right":                                   # right-bound books (vertical text): the right page first
        order = {"R": 0, "S": 0, "L": 1}
        pages.sort(key=lambda d: (d["scan"], order[d["side"]]))
    spreads = [(i, a["split"]["x"], a["w"]) for i, a in enumerate(analyses) if a["split"]]
    odd = [spreads[k][0] for k in consistent([s[1] for s in spreads], [s[2] for s in spreads])] if len(spreads) >= 4 else []
    info = dict(size=name, mm=[round(sw, 1), round(sh, 1)], dpi=round(out_dpi), scale=round(f, 3),
                spreads=sum(a["spread"] for a in analyses), split_check=[i + 1 for i in odd],
                dewarped=sum(1 for _, _, p in parts if p.get("dewarp")),
                overhead=sum(1 for a in analyses if a.get("sv600")),
                hand_check=[j + 1 for j, q in enumerate(pages)
                            if (analyses[q["scan"]]["parts"][q["part"]].get("hand") or {}).get("clearance", 1e9) <= HAND_ON_PRINT])
    return pages, info


def _keep_ink(ink, r, pos, canvas, margin=.004):
    """Every mark on the page (ink: its box on the trimmed page, analysed px) stays on the paper: the page is moved,
    or reduced about the middle of its marks when they are wider (taller) than the paper. The text block alone was
    not enough: a column it missed went off the paper (METI 2009 104_R, 114_R, 2026-12-01)."""
    cw, ch = canvas
    mx, my = margin * cw, margin * ch
    iw, ih = ink[2] - ink[0], ink[3] - ink[1]
    q = min(1.0, (cw - 2 * mx) / max(1, r * iw), (ch - 2 * my) / max(1, r * ih))
    px, py = pos
    if q < 1:
        cx, cy = (ink[0] + ink[2]) / 2, (ink[1] + ink[3]) / 2
        px, py = px + r * cx - r * q * cx, py + r * cy - r * q * cy
        r *= q
    px += max(0, mx - (r * ink[0] + px)) - max(0, r * ink[2] + px - (cw - mx))
    py += max(0, my - (r * ink[1] + py)) - max(0, r * ink[3] + py - (ch - my))
    return r, (px, py)


def ink_box(view_img, side="S", text=None, q=4, dark=128):
    """The box (x0, y0, x1, y1) of the page's print on a cleaned page (after the clear_* steps): the text block
    (text, if given) and every glyph-sized mark in a line of print, i.e. with another such mark beside it (a column
    margins.text_box missed: METI 2009 104_R, 114_R, 2026-12-01), and blocks with white glyphs in them (a thumb tab).
    Glyph-sized: at least half a glyph high or wide, .35 glyph across, at most 3 glyphs high and 8 wide. Not counted:
    what the cleanup left of the other pages' edges (thin pieces stacked one above another, specks, dark bands),
    marks touching the top or bottom edge (the dark wedge where the page lifts), but for a tab, the outer edge of
    a half of a spread (side L / R) and, given the text block, the marks in its outer corners (beyond it by more than
    2 glyphs on the outer side, and above or below it); counting those reduced 45 of 306 pages by up to 9% to keep
    that dirt on the paper. None if there is nothing."""
    g = view_img if view_img.ndim == 2 else cv2.cvtColor(view_img, cv2.COLOR_BGR2GRAY)
    h, w = g.shape
    small = (cv2.resize((g < dark).astype(np.uint8) * 255, (max(1, w // q), max(1, h // q)),
                        interpolation=cv2.INTER_AREA) > 0).astype(np.uint8)
    n, lab, st, cen = cv2.connectedComponentsWithStats(small, connectivity=8)
    ch = char_height(small > 0, (n, st, cen)) or max(4, h // q // 60)
    cand, keep = [], []
    grey = cv2.resize(g, (small.shape[1], small.shape[0]), interpolation=cv2.INTER_AREA) < TAB_GREY
    boxes = [[x0 * q, y0 * q, x1 * q, y1 * q] for x0, y0, x1, y1 in tabs(grey, ch)]
    for i in range(1, n):
        x, y, bw, bh, _ = st[i]
        if y == 0 or y + bh >= small.shape[0]:
            continue
        outer = (side == "L" and x == 0) or (side == "R" and x + bw >= small.shape[1])
        if text and side in ("L", "R") and not outer:
            # nor the outer corners' dirt: beyond the text block's outer side by more than 2 glyphs and above or below
            # it (the other pages' edges in the corner's shadow, left by the cleanup as two dark blobs side by side:
            # METI 2015 162_L, 2007 140_L, 2021 182_L; the page came out up to 5% smaller, 0.2.0). A running head or
            # a page number is level with the block's edge or inside it
            tx0, ty0, tx1, ty1 = (v / q for v in text)
            beyond = x + bw < tx0 - 2 * ch if side == "L" else x > tx1 + 2 * ch
            outer = beyond and (y + bh < ty0 or y > ty1)
        if max(bw, bh) >= .5 * ch and min(bw, bh) >= .35 * ch and bh <= 3 * ch and bw <= 8 * ch and not outer:
            cand.append(i)
    if cand:
        c = st[cand]
        cy = c[:, 1] + c[:, 3] / 2
        for j, i in enumerate(cand):
            gap = np.maximum(c[:, 0] - (c[j, 0] + c[j, 2]), c[j, 0] - (c[:, 0] + c[:, 2]))   # horizontal gap
            if ((np.abs(cy - cy[j]) < .5 * ch) & (gap > 0) & (gap < 2.5 * ch)).any():
                keep.append(i)
    boxes += [[st[i, 0] * q, st[i, 1] * q, (st[i, 0] + st[i, 2]) * q, (st[i, 1] + st[i, 3]) * q] for i in keep]
    if text:
        boxes.append(list(text))
    if not boxes:
        return None
    b = np.array(boxes)
    return [int(b[:, 0].min()), int(b[:, 1].min()), int(min(w, b[:, 2].max())), int(min(h, b[:, 3].max()))]


def cut(img, part, s=1.0, white=255, base=None):
    """One page out of a scan as shown (img; s = its pixels per analysed pixel, > 1 after super-resolution):
    the half, straightened, dewarped (if analysed so), trimmed to the paper. Grey or colour.
    base: the grey scan as analysed, needed for a dewarped part whose tables were not kept (the curl is measured
    again on it, so the tables are the analysed ones). A part whose dewarp["maps"] names an .npz file (book: stored
    by the analysis, not carried between processes: 2 MB a page) is warped with those tables."""
    half = _side(img, part, s, white)
    if part["angle"] or part.get("shear"):
        half, _ = straighten(half, part["angle"], part.get("shear", 0.0), white)
    if part.get("dewarp"):
        spine = "right" if part["side"] == "L" else "left"
        if isinstance(part["dewarp"].get("maps"), str):
            with np.load(part["dewarp"]["maps"]) as z:
                mx, my = z["mx"], z["my"]
        elif isinstance(part["dewarp"].get("maps"), tuple):          # analyse(maps=True), in the same process
            mx, my = part["dewarp"]["maps"]
        else:
            _, mx, my, _ = dw.dewarp(_half(base, part), spine, vertical=part["dewarp"].get("vertical", True),
                                     **DEWARP_METHOD)
        half = dw.apply(half, mx, my, part["dewarp"]["size"], s)
    b = [round(v * s) for v in part["box"]]
    return half[b[1]:b[3], b[0]:b[2]]


def open_line(d, length, axis):
    """cv2.morphologyEx(d, MORPH_OPEN, a line of `length` ones) with the same pixels (OpenCV's anchor and border kept),
    from runs of set pixels: a run survives whole if it is at least `length` long. axis 1: rows (kernel (1, length)),
    axis 0: columns. OpenCV takes ~1.5 s for a column line of a third of a 600 dpi page; this, ~0.1 s (12-08)."""
    x = np.ascontiguousarray(d.T if axis == 0 else d)
    full = np.zeros(x.shape, np.uint8)
    # rows that can hold a surviving run (one at the image's edge survives from length - length // 2 pixels)
    keep = np.flatnonzero(np.count_nonzero(x, axis=1) >= length - length // 2)
    if not len(keep):
        return np.ascontiguousarray(full.T) if axis == 0 else full
    x = x[keep]
    rows, n = x.shape
    p = np.zeros((rows, n + 2), np.int8)
    p[:, 1:-1] = x > 0
    df = np.diff(p, axis=1)
    r, s = np.nonzero(df == 1)
    e = np.nonzero(df == -1)[1] - 1
    a = length // 2
    b = length - 1 - a
    # OpenCV's border: outside the image counts as set for the erosion, so a run at the edge keeps its edge pixels
    lo = np.where(s == 0, 0, s + a)
    hi = np.where(e == n - 1, n - 1, e - b)
    ok = lo <= hi
    r, lo, hi = r[ok], np.maximum(lo[ok] - b, 0), np.minimum(hi[ok] + a, n - 1)
    mark = np.zeros((rows, n + 1), np.int32)
    np.add.at(mark, (r, lo), 1)
    np.add.at(mark, (r, hi + 1), -1)
    full[keep] = np.cumsum(mark[:, :n], axis=1) > 0
    return np.ascontiguousarray(full.T) if axis == 0 else full


def clear_ground(view_img, dark=110, min_share=.002):
    """White over the scanner ground left inside the trimmed page (after illum.view): where the page curls near
    the spine, the black ground shows as a wedge at the top or bottom that page_box cannot trim (it never cuts the
    spine side). Taken: dark areas that survive an opening wider than any stroke (so no glyph is part of them),
    touch the page's edge, and are large. Glyph pixels are never changed. Returns the image (a copy if changed)."""
    g = view_img if view_img.ndim == 2 else cv2.cvtColor(view_img, cv2.COLOR_BGR2GRAY)
    h, w = g.shape
    k = max(9, round(min(h, w) / 70)) | 1                    # 400 dpi A5: 31 px, wider than any stroke
    d = (g < dark).astype(np.uint8)
    solid = cv2.morphologyEx(d, cv2.MORPH_OPEN, np.ones((k, k), np.uint8))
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
        line = open_line(d, w // 3, 1) if horiz else open_line(d, h // 3, 0)
        if not line.any():
            continue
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


def tabs(mask, ch, rows=None):
    """Printed blocks with white glyphs in them: thumb tabs on the outer edge (METI 2009 112_R 研修所, 116_L 外局,
    2026-12-01). mask: pixels not white (< TAB_GREY: a tab is grey grain with light patches around its glyphs, which
    are white, 255; at 160 the patches joined the glyphs and no hole was left). Pieces are
    grouped (dilated by a quarter glyph); a group is a tab when it is 1.5 glyphs wide or more (a stripe of the other
    pages' edges was under one), 2 to 12 glyphs high, not white over .4 of its box or more (the tabs of 2009: .72 to
    .78; of 2008 / 2011 / 2014 / 2015 / 2017 / 2022 .45 to .60, lighter: at .6 they were wiped, METI 4cdc5ea
    2026-12-02) and holds two or more white holes of glyph size (.6 to 3 body glyphs: a tab's glyphs are larger; a
    line of print, dilated, closes its gaps and has none). On all 306 pages of 2009 it found the 7 tabs and one small
    inverse heading, nothing else.
    rows: (top, bottom) of the text block in mask pixels; a tab stands beside the print, so a group whose middle is
    above or below it is not one (in make, the grainy shadow in the top corner of 2009 索引, 2 pages, passed every
    other test and was kept; it lay wholly above the running head). Returns [(x0, y0, x1, y1)] in mask pixels."""
    k = max(1, round(ch / 4)) | 1
    n, _, st, _ = cv2.connectedComponentsWithStats(cv2.dilate(mask.astype(np.uint8), np.ones((k, k), np.uint8)),
                                                   connectivity=8)
    out = []
    for x, y, bw, bh, _ in st[1:]:
        if bw < 1.5 * ch or bh < 2 * ch or bh > 12 * ch:
            continue
        if rows is not None and not rows[0] <= y + bh / 2 <= rows[1]:
            continue
        sub = mask[y:y + bh, x:x + bw]
        if sub.mean() < .4:
            continue
        closed = sub.astype(bool).copy()
        # the tab's edge is broken by its grain, and a glyph cut by the paper's edge runs into the light rim inside
        # the group's box: closed over two pixels, it is a hole of its own (METI 2010 0_R 本: joined to the rim, it
        # was not counted; the tab passed on a speck of grain and was wiped once the shadow's tone was darkened)
        r = 2
        closed[:r, :] = True
        closed[-r:, :] = True
        closed[:, :r] = True
        closed[:, -r:] = True
        m, _, hs, _ = cv2.connectedComponentsWithStats((~closed).astype(np.uint8), connectivity=4)
        holes = sum(1 for hx, hy, hw, hh, _ in hs[1:] if hx > 0 and hy > 0 and hx + hw < bw and hy + hh < bh
                    and .6 * ch <= max(hw, hh) <= 3 * ch)
        if holes >= 2:
            out.append((int(x), int(y), int(x + bw), int(y + bh)))
    return out


def clear_outer(view_img, part, s=1.0, dark=160, pad=.02):
    """White over the outer margin of a half of a spread, up to the text block (after illum.view). A copy of an
    open book shows the edges of the other pages beyond the outer edge of the page as grey stripes and broken
    lines (test books 2009 / 2013, 2026-11-29: on most left pages), and page_box leaves them in when they are
    not darker than the paper over a whole band. What is wiped: from the outer edge to `pad` (share of the width)
    short of the text block, and never past a glyph: a mark at least .6 glyph wide, or one that sits in a row with
    another that is not thin (a page number at the outer corner, "— 12 —"), stops it `pad` before itself. The stripes are pieces
    narrower than that, stacked one above another; a mark touching the page's edge (the dark corner where the page
    curls) is not a glyph either, unless it is a block with white glyphs in it (tabs: a thumb tab, which
    touches the edge and stops the wipe too). Glyph pixels are never changed. Returns the image (a copy if
    changed)."""
    if part["side"] not in ("L", "R") or not part.get("text"):
        return view_img
    g = view_img if view_img.ndim == 2 else cv2.cvtColor(view_img, cv2.COLOR_BGR2GRAY)
    h, w = g.shape
    t = [round(v * s) for v in part["text"]]
    p = round(pad * w)
    left = part["side"] == "L"                                   # the outer side: left on a left page
    limit = t[0] - p if left else w - (t[2] + p)                 # width of the band from the outer edge
    q = 4 if w > 2000 else 1
    if limit < 2 * q:            # nothing to wipe (an empty band crashed OpenCV: 2009 特許庁 p. 35 in make, text 76 px
        return view_img          # from the edge, pad 75)
    small = cv2.resize(g, (w // q, h // q), interpolation=cv2.INTER_AREA)
    m = small < dark
    ch = char_height(m) or max(8, h // q // 60)
    band_x0 = 0 if left else (w - limit) // q
    band = m[:, band_x0:band_x0 + limit // q] if left else m[:, band_x0:]
    n, lab, st, _ = cv2.connectedComponentsWithStats(band.astype(np.uint8), connectivity=8)
    tg = small < TAB_GREY
    tg = tg[:, :limit // q] if left else tg[:, (w - limit) // q:]
    tab = np.array([[x0, y0, x1 - x0, y1 - y0, 0] for x0, y0, x1, y1 in tabs(tg, ch, (t[1] / q, t[3] / q))],
                   np.int64).reshape(-1, 5)
    st = st[1:]
    st = st[(st[:, 3] >= .3 * ch) & (st[:, 3] <= 3 * ch)]       # specks and long lines are never glyphs
    wide = st[:, 2] >= .6 * ch
    cy = st[:, 1] + st[:, 3] / 2
    solid = st[:, 2] >= .3 * ch                                  # a digit; not a piece of a stripe
    bw, bh = band.shape[1], band.shape[0]
    edge = (st[:, 1] <= 1) | (st[:, 1] + st[:, 3] >= bh - 1) | \
        ((st[:, 0] <= 1) if left else (st[:, 0] + st[:, 2] >= bw - 1))     # the dark corner of a curled page
    # grain: the scan's dark ground and the stacked page edges come out of view as glyph-sized specks in a light grey
    # field (METI 2009 160_L, 2019 76_L); such a speck sat in a "row" with its neighbours and stopped the wipe at the
    # page's edge. Light grey (160-230) around a mark, over two glyphs: around the glyphs of the text at most .06
    # (95th percentile, 2009 / 2019), around the specks .06 to .45, mostly over .12. Over .1 is grain, not a glyph.
    k = int(2 * ch) | 1
    lg_all = cv2.blur(((small >= dark) & (small < TAB_GREY)).astype(np.float32), (k, k))
    lgrey = lg_all[:, band_x0:band_x0 + bw]
    cxs = np.clip(st[:, 0] + st[:, 2] // 2, 0, bw - 1)
    cys = np.clip(st[:, 1] + st[:, 3] // 2, 0, bh - 1)
    grain = lgrey[cys, cxs] > .1
    inner = (st[:, 0] + st[:, 2]) * q >= t[0] - ch * q if left else (st[:, 0] + band_x0) * q <= t[2] + ch * q
    grain &= ~inner                                              # beside the text block a mark is print (2009 108_L 室)
    # a row: another solid mark beside it on the line, not a clump of grain (one made a piece of a stripe of the page
    # edges into a "row" 36 px from the edge: METI 2015 index_4_L, nothing of the margin was wiped)
    partner = solid & ~grain
    row = np.array([((np.abs(cy - cy[i]) < .5 * ch) & (np.abs(st[:, 0] - st[i, 0]) > .2 * ch)
                     & (np.abs(st[:, 0] - st[i, 0]) < 2 * ch) & partner).any() for i in range(len(st))], bool)
    # above or below the text block a mark alone is not print: the scanner's black ground left in a corner, a few
    # pixels short of the edge after deskew, stopped the wipe of the whole margin (METI 2011 index_20_L: a wedge 1.3
    # glyphs wide, 6 px above the bottom; the grain of the margin stayed on 12 index pages). A page number there sits in
    # a row ("— 12 —")
    rows_t = (cy * q >= t[1] - ch * q) & (cy * q <= t[3] + ch * q)
    mark = ((wide & rows_t) | row) & ~grain
    glyph = np.vstack([st[mark & ~edge], tab])
    if len(glyph):
        reach = glyph[:, 0].min() if left else bw - (glyph[:, 0] + glyph[:, 2]).max()
        limit = min(limit, reach * q - p)
    # nor past a printed frame or rule: ink joined to what lies 2 glyphs or more inside the text block (an advert's
    # box, its side line in the margin and its top and bottom lines running into the block: METI 2014 index_0_L lost
    # the side line once the text block no longer reached it, 0.2.1). The edges of the other pages never run into the
    # text; the dark corners touching the top or bottom edge are left out
    fn, _, fs, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
    fs = fs[1:]
    sw_ = small.shape[1]
    into = fs[:, 0] + fs[:, 2] >= t[0] / q + 2 * ch if left else fs[:, 0] <= t[2] / q - 2 * ch
    out_ = fs[:, 0] < limit / q if left else fs[:, 0] + fs[:, 2] > sw_ - limit / q
    frame = fs[into & out_ & (fs[:, 1] > 1) & (fs[:, 1] + fs[:, 3] < small.shape[0] - 1) & (fs[:, 3] >= 3 * ch)]
    if len(frame):
        reach = frame[:, 0].min() if left else sw_ - (frame[:, 0] + frame[:, 2]).max()
        limit = min(limit, reach * q - p)
    # the wipe never cuts a mark in two: its edge moves to `pad` short of any mark it would cross (2009 108_L, 144_L:
    # the first glyph of a line stood out of the text block's 1st percentile and lost its left half). The marks are
    # joined over a third of a glyph first: at 1/4 a glyph's thin strokes fade and it falls apart into pieces
    kj = max(3, int(ch / 3)) | 1
    more = int(2 * ch)                                           # past the band, so a mark across its edge is seen
    wide_band = m[:, :band_x0 + bw + more] if left else m[:, max(0, band_x0 - more):]
    jn, _, js, _ = cv2.connectedComponentsWithStats(cv2.dilate(wide_band.astype(np.uint8),
                                                               np.ones((kj, kj), np.uint8)), connectivity=8)
    js = js[1:]
    if not left:
        js[:, 0] -= band_x0 - max(0, band_x0 - more)             # in band coordinates
    js = js[(js[:, 3] <= 4 * ch) & (js[:, 1] > 1) & (js[:, 1] + js[:, 3] < bh - 1)]   # not a stripe, not the corner
    # nor a clump of grain away from the text (light grey over .1 around it, as for the marks above): joined, the
    # grain of a shadowed margin is a chain of clumps, and the wipe stepped back over them to the page's edge (METI
    # 2015 index_4_L, 2011 index_26_L and others: nothing of the margin was wiped)
    jx = np.clip(js[:, 0] + js[:, 2] // 2 + (0 if left else band_x0), 0, small.shape[1] - 1)
    jy = np.clip(js[:, 1] + js[:, 3] // 2, 0, small.shape[0] - 1)
    j_inner = (js[:, 0] + js[:, 2]) * q >= t[0] - ch * q if left else (js[:, 0] + band_x0) * q <= t[2] + ch * q
    js = js[~((lg_all[jy, jx] > .1) & ~j_inner)]
    for _ in range(20):
        if limit <= 0:
            break
        cut_at = limit / q if left else (w - limit) / q - band_x0
        crossed = (js[:, 0] < cut_at) & (js[:, 0] + js[:, 2] > cut_at)
        if not crossed.any():
            break
        reach = js[crossed, 0].min() if left else bw - (js[crossed, 0] + js[crossed, 2]).max()
        limit = min(limit - 1, reach * q - p)
    if limit <= 0:
        return view_img
    out = view_img.copy()
    if left:
        out[:, :limit] = 255
    else:
        out[:, w - limit:] = 255
    x0 = 0 if left else band_x0 * q                              # a tab in the wiped part stays as it was
    for tx, ty, tw, th, _ in tab:
        ys, xs = slice(ty * q, (ty + th) * q), slice(x0 + tx * q, x0 + (tx + tw) * q)
        out[ys, xs] = view_img[ys, xs]
    return out


def clear_spine(view_img, part, s=1.0, dark=160, pad=.7, lean=.1):
    """White over the margin at the spine of a page cut out of a spread (layout_images), beyond the last print of
    each row: the grain the binding shadow leaves beside the last column and its wedge in the top corner (METI 2019
    134_L, 2026-12-02). Print: a mark of glyph size (.3 to 3 glyphs high, .25 to 4 wide) on white paper (light grey
    160-230 over at most `lean` of the two glyphs around it: grain is a light grey field, see clear_outer); a mark at
    least half a glyph high and wide in a row with print, within 2.5 glyphs of it and .8 glyph up or down, followed
    out along the line (a glyph sunk in the shadow sits in grain and lower: 2009 110_L, 文 at the end of a name; the
    specks of grain are smaller); and any larger mark that ends within half a glyph of the text block's spine side (a
    figure, a rule; the grey wedge where the page lifts reaches past it). Light print that view breaks into thin
    pieces is looked at again with the pieces joined (running heads, glyphs sunk in the shadow: see below).
    Each row is wiped from `pad` glyphs beyond the last print within 1.5 glyphs above or below it, and never inside
    the text block's width in a row with print or beside the block (its height and a glyph more); a row with no
    print near, above or below the block, in its spine half (the wedge reaches into the text's width). Print and the pixels next to it are never changed. Returns the image (a copy if changed)."""
    if part["side"] not in ("L", "R") or not part.get("text"):
        return view_img
    g = view_img if view_img.ndim == 2 else cv2.cvtColor(view_img, cv2.COLOR_BGR2GRAY)
    h, w = g.shape
    q = 2 if w > 2000 else 1          # at 1/4 the thin strokes of a glyph fade and it falls apart (2019 柱の「庁」)
    flip = part["side"] == "R"                                    # work with the spine on the right
    small = cv2.resize(g, (w // q, h // q), interpolation=cv2.INTER_AREA)
    if flip:
        small = small[:, ::-1]
    sh, sw = small.shape
    t = [round(v * s) for v in part["text"]]
    text_end = (w - t[0] if flip else t[2]) // q                  # the text block's spine side, small and flipped
    m = small < dark
    n, lab, st, cen = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
    ch = char_height(m, (n, st, cen)) or max(8, sh // 60)
    st = st[1:]
    x, y, bw, bh = st[:, 0], st[:, 1], st[:, 2], st[:, 3]
    e = max(2, round(.2 * ch))                                   # at the edge (the wedge stopped 2 px short)
    edge = (x <= e) | (y <= e) | (x + bw >= sw - e) | (y + bh >= sh - e)
    sized = (bh >= .3 * ch) & (bh <= 3 * ch) & (bw >= .25 * ch) & (bw <= 4 * ch) & ~edge
    # nor a piece of the streak along the spine edge: within half a glyph of it, under .4 glyph wide and three times
    # as high (METI 2010 46_R: 12 x 58 px, 17 px short of the edge, kept as print, and the grey band beside the
    # last lines stayed with it; 82_R, 136_R)
    sized &= ~((x + bw >= sw - .5 * ch) & (bw <= .4 * ch) & (bh >= 3 * bw))
    # ... and within a glyph of it when it lies more than 2 glyphs beyond the text block (METI 1995 honbun_224_L: a
    # piece 7 x 39 px at half size, .84 glyph from the edge and 5 glyphs past the block, kept as print, and a short
    # vertical line stayed by the spine)
    sized &= ~((x + bw >= sw - ch) & (x > text_end + 2 * ch) & (bw <= .4 * ch) & (bh >= 3 * bw))
    big = ((bh > 3 * ch) | (bw > 4 * ch)) & ~edge & (x + bw <= text_end + .5 * ch)
    # nor the wedge in the top (bottom) corner when it stops a few pixels short of the border: wholly above (below)
    # the text block, starting within 2 glyphs of the top (bottom) and filling under .3 of its box; a rule or a figure
    # fills more or reaches into the block's rows (METI 2010 122_L, 136_L: .13 / .21, 16 / 55 px from the top at
    # half size, kept as print, and the grey wedge stayed)
    tb0, tb1 = t[1] // q, t[3] // q
    wedge = (((y + bh <= tb0) & (y <= 2 * ch)) | ((y >= tb1) & (y + bh >= sh - 2 * ch))) & \
        (st[:, 4] < .3 * bw * bh)
    big &= ~wedge
    # the wedge as one grey patch: a component of the image under 230 that comes within two glyphs (or 3% of the
    # height, for small print: 2009 0_L, glyphs 15 px, the patch 20 px short of the edge and 40 from the top; 232_L,
    # 57 px from the top of 2482, where the glyph height read 35 or 27 as the smoothing changed) of the
    # spine edge and of the top (bottom) of the paper, larger than a glyph's square. Its dark core wholly above
    # (below) the text block is not print, of whatever size (METI 2010 18_L: a core of 1.4 glyphs at 1/3 fill, 12 px
    # short of the edge, was taken for a glyph and the wedge stayed); the patch is wiped below if no print is in it
    ln, llab, lst, _ = cv2.connectedComponentsWithStats((small < 230).astype(np.uint8), connectivity=8)
    reach = max(2 * ch, .03 * sh)
    ends = (lst[:, 1] <= reach) | (lst[:, 1] + lst[:, 3] >= sh - reach)
    # or a smaller one against the spine edge, within .3 glyph of it and a fifth of a glyph's square (METI 2010 22_L /
    # 28_L / 32_L: a dark triangle 9 px short of the edge, its patch .84 / .27 / .73 of a glyph's square, kept as a
    # glyph; print does not come that close to the cut edge)
    wl = ends & (((lst[:, 0] + lst[:, 2] >= sw - reach) & (lst[:, 4] > ch * ch)) |
                 ((lst[:, 0] + lst[:, 2] >= sw - .3 * ch) & (lst[:, 4] > .2 * ch * ch)))
    wl[0] = False
    light_of = np.zeros(n, np.int64)                              # the grey patch each dark mark lies in
    light_of[lab[m]] = llab[m]
    # (or starting above (ending below) it, at under .3 of its box: a figure or a rule fills more; 2010 136_L, after
    # the deep-shadow denoising: a core 6 glyphs high at .14, 1 glyph into the block's rows)
    sparse = st[:, 4] < .3 * bw * bh
    corner = wl[light_of[1:]] & ((y + bh <= tb0) | (y >= tb1) | (sparse & ((y < tb0) | (y + bh > tb1))))
    sized &= ~corner
    big &= ~corner
    k = int(2 * ch) | 1
    lgrey = cv2.blur(((small >= dark) & (small < TAB_GREY)).astype(np.float32), (k, k))
    on_white = lgrey[np.clip(y + bh // 2, 0, sh - 1), np.clip(x + bw // 2, 0, sw - 1)] <= lean
    printed = (sized & on_white) | big
    glyphlike = sized & (bh >= .5 * ch) & (bw >= .5 * ch)
    cy = y + bh / 2
    for _ in range(50):                                           # along the row, out to the spine
        src = np.nonzero(printed)[0]
        cand = np.nonzero(glyphlike & ~printed)[0]
        add = [i for i in cand if ((np.abs(cy[src] - cy[i]) < .8 * ch) & (x[i] - (x[src] + bw[src]) < 2.5 * ch)
                                   & (x[i] + bw[i] > x[src])).any()]
        if not add:
            break
        printed[add] = True
    # a mark of glyph size in the text block's rows that the block's spine side runs through is print, also in the
    # grey of the shadow: the rows are wiped from the block's edge on and would cut it in two (METI 2010 208_R: 審 of
    # 審査官 alone at the end of its line, three in the column, left out of the box's 99th percentile). Above or below
    # the block such marks are the wedge's specks
    printed |= sized & (x < text_end) & (x + bw > text_end) & (y >= tb0) & (y + bh <= tb1)
    keep = np.isin(lab, np.nonzero(printed)[0] + 1)
    boxes = list(st[printed, :4])
    # light print: view leaves a light glyph as thin pieces, none of glyph size, and its row was taken for the empty
    # wedge (METI, 4cdc5ea 2026-12-02: the running heads 特許庁 of 2011 / 2014 / 2015 / 2017 / 2020, 室 sunk in the
    # shadow of 2025 110_R). The pieces joined over a third of a glyph: a group of glyph size on white paper, or one
    # of half a glyph in a row with print, is print too, and so are the two cases below. Only groups without any
    # print found above are looked at, so a page where every glyph was whole is cleaned as before
    kj = max(3, int(ch / 3)) | 1
    jn, jlab, js, _ = cv2.connectedComponentsWithStats(cv2.dilate(m.astype(np.uint8), np.ones((kj, kj), np.uint8)),
                                                       connectivity=8)
    js = js[1:, :4].copy()
    js[:, :2] += kj // 2                                          # the box of the marks, not of the dilation
    js[:, 2:] = np.maximum(1, js[:, 2:] - 2 * (kj // 2))
    gx, gy, gw, gh = js[:, 0], js[:, 1], js[:, 2], js[:, 3]
    has = np.zeros(jn, bool)
    has[np.unique(jlab[keep])] = True
    core = np.zeros(jn, bool)                                     # nor the wedge's core, joined
    core[np.unique(jlab[np.isin(lab, np.nonzero(corner)[0] + 1)])] = True
    core[0] = False
    gedge = (gx <= e) | (gy <= e) | (gx + gw >= sw - e) | (gy + gh >= sh - e) | core[1:] | \
        ((gx + gw >= sw - .5 * ch) & (gw <= .4 * ch) & (gh >= 3 * gw)) | \
        ((gx + gw >= sw - ch) & (gx > text_end + 2 * ch) & (gw <= .4 * ch) & (gh >= 3 * gw))   # the streak, joined
    gsized = (gh >= .3 * ch) & (gh <= 3 * ch) & (gw >= .25 * ch) & (gw <= 4 * ch) & ~gedge & ~has[1:]
    gwhite = lgrey[np.clip(gy + gh // 2, 0, sh - 1), np.clip(gx + gw // 2, 0, sw - 1)] <= lean
    gprint = gsized & gwhite
    # followed along a row: half a glyph high and, for a narrow digit (2022 76_R: the 1 of "1." beside 第8条), .15
    # wide, in light grey up to twice `lean` (joined, the specks of grain beside the last column reach glyph size)
    glike = (gh >= .5 * ch) & (gh <= 3 * ch) & (gw >= .15 * ch) & (gw <= 4 * ch) & ~gedge & ~has[1:] & \
        (lgrey[np.clip(gy + gh // 2, 0, sh - 1), np.clip(gx + gw // 2, 0, sw - 1)] <= 2 * lean)
    gcy = gy + gh / 2
    # a line of three or more glyphs side by side within the text's width (on the line within .3 glyph, gaps under
    # 1.5 glyphs), in light grey up to .3: a running head on grey paper (1995 50_L 通商政策局: .12 to .23 around
    # its glyphs; the specks of grain are not of glyph size and do not line up)
    cand = np.nonzero(gsized & (gh >= .7 * ch) & (gw >= .5 * ch) & (gh <= 2 * ch) & (gw <= 2 * ch)
                      & (gx + gw <= text_end)
                      & (lgrey[np.clip(gy + gh // 2, 0, sh - 1), np.clip(gx + gw // 2, 0, sw - 1)] <= .3))[0]
    cand = cand[np.argsort(gx[cand])]
    for i in cand:
        run = [i]
        for j in cand:
            if gx[j] > gx[run[-1]] and abs(gcy[j] - gcy[i]) < .3 * ch and \
                    gx[j] - (gx[run[-1]] + gw[run[-1]]) < 1.5 * ch:
                run.append(j)
        if len(run) >= 3:
            gprint[run] = True
    for _ in range(50):
        src = np.vstack([st[printed, :4], js[gprint]])
        scy = src[:, 1] + src[:, 3] / 2
        add = [i for i in np.nonzero(glike & ~gprint)[0]
               if ((np.abs(scy - gcy[i]) < .8 * ch) & (gx[i] - (src[:, 0] + src[:, 2]) < 2.5 * ch)
                   & (gx[i] + gw[i] > src[:, 0])).any()]
        if not add:
            break
        gprint[add] = True
    # a glyph sunk in the shadow far out along its line (a table: 室 ... 長, 7 glyphs apart, 2025 110_R): of glyph
    # size and on the line of a glyph found above (within .3 glyph), in light grey up to twice `lean` (its own grey
    # edges count: 室 .11 to .13)
    if printed.any():
        pcy = np.concatenate([cy[printed], gcy[gprint]])
        sq = gsized & (gh >= .7 * ch) & (gw >= .7 * ch) & (gh <= 1.5 * ch) & (gw <= 1.5 * ch) & ~gprint & \
            (lgrey[np.clip(gy + gh // 2, 0, sh - 1), np.clip(gx + gw // 2, 0, sw - 1)] <= 2 * lean)
        for i in np.nonzero(sq)[0]:
            if (np.abs(pcy - gcy[i]) < .3 * ch).any():
                gprint[i] = True
    if gprint.any():
        keep |= np.isin(jlab, np.nonzero(gprint)[0] + 1) & m
        boxes += list(js[gprint])
    # the wedge's grey patches with no print in them (nor next to it) and no mark of glyph size left unexplained:
    # wiped whole, also inside the text's width, where the rows below keep everything (METI 2009 160_L: the wedge
    # and the grain down the edge to 雄, 9 glyphs high, 3 glyphs into the block's width)
    # When a patch runs on down the edge to print, its part above (below) the text block is still wiped if that part
    # holds neither (METI 2010 136_L: a smoother wedge after the deep-shadow denoising, joined to the edge grain
    # beside the first lines, 12 glyphs high)
    near_keep = cv2.dilate(keep.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
    kept = np.zeros(n, bool)
    kept[np.unique(lab[keep])] = True
    unexplained = sized & ~kept[1:]
    outside = np.zeros(sh, bool)                                  # rows above / below the text block
    outside[:tb0], outside[tb1:] = True, True
    bad = np.zeros(ln, bool)
    bad[np.unique(llab[near_keep])] = True
    bad[light_of[1:][unexplained]] = True
    bad_out = np.zeros(ln, bool)
    bad_out[np.unique(llab[near_keep & outside[:, None]])] = True
    bad_out[light_of[1:][unexplained & outside[np.clip(cy.astype(int), 0, sh - 1)]]] = True
    wedge_px = (wl & ~bad)[llab] | ((wl & ~bad_out)[llab] & outside[:, None])
    # with its light fringe (230 to white) within half a glyph: the wedge fades out over it and stayed as a grey
    # triangle (METI 2010 28_L / 32_L)
    if wedge_px.any():
        kf = int(ch / 2) | 1
        wedge_px |= cv2.dilate(wedge_px.astype(np.uint8), np.ones((kf, kf), np.uint8)).astype(bool) & (small < 255)
    if not boxes:                    # no print found: only the wedge (2009 0_L, the inside of the cover)
        return _wipe_spine(view_img, wedge_px & ~keep, keep, flip, q)
    right = np.full(sh, -1, np.int64)                             # per row: the right end of its print
    for bx, by, bbw, bbh in boxes:
        y0, y1 = max(0, int(by - 1.5 * ch)), min(sh, int(by + bbh + 1.5 * ch))
        right[y0:y1] = np.maximum(right[y0:y1], bx + bbw)
    empty = right < 0
    start = right + int(round(pad * ch))
    # nothing inside the text block's width is wiped in a row with print, nor beside the block: a line sunk in the
    # shadow sits in grain as a whole and is not told from it (2009 186_R 主任方式審査専, 134_L 昭 徳), nor is the first
    # glyph of a running head at the spine (2009 186_R 特); a row with no print near, above or below the block: the
    # spine half (the wedge)
    inside = ~empty
    r0, r1 = max(0, int(t[1] // q - ch)), min(sh, int(t[3] // q + ch))
    inside[r0:r1] = True
    # a last line just past the block's end, sunk in the shadow, joins the lines above it into one group (2008 94_R:
    # "of Trade and Industry", English small print .4 glyph high): the rows of such a group, within the text's width
    # and at most 6 glyphs high and holding print found above (grain alone, the wedge, never), are the block's too
    near_block = (gy < r1) & (gy + gh > r0) & ((gy < r0) | (gy + gh > r1)) & (gh <= 6 * ch) & \
        (gx + gw <= text_end + .5 * ch) & ~gedge & has[1:]
    for i in np.nonzero(near_block)[0]:
        inside[max(0, gy[i]):min(sh, gy[i] + gh[i])] = True
    start[inside] = np.maximum(start[inside], text_end + int(round(.3 * ch)))
    start[~inside] = sw // 2
    start = np.minimum(sw, start)
    wipe = ((np.arange(sw)[None, :] >= start[:, None]) | wedge_px) & ~keep
    return _wipe_spine(view_img, wipe, keep, flip, q)


def _wipe_spine(view_img, wipe, keep, flip, q):
    """clear_spine's last step: white over `wipe` (small, flipped) at full size, never next to `keep`."""
    if not wipe.any():
        return view_img
    h, w = view_img.shape[:2]
    if flip:
        wipe, keep = wipe[:, ::-1], keep[:, ::-1]
    full = cv2.resize(wipe.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST).astype(bool)
    near = cv2.dilate(cv2.resize(keep.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST),
                      np.ones((2 * q + 1, 2 * q + 1), np.uint8)).astype(bool)
    out = view_img.copy()
    out[full & ~near] = 255
    return out


def edge_lines(view_img, part, s=1.0, dark=235, pad=.012, edge=.015):
    """The page's physical edge left inside the trimmed page as thin lines (after illum.view): an L at a corner, a
    line along the top or bottom, a short bar at the side (single-page scans of a book, 0.1.2b1 trial 2026-11-30:
    ch.11 p. 10). The lines are faint grey in part (`dark` just below the white paper: at 160 their grey parts
    stayed). Looked for only in the margins, `pad` (share of the side) outside the text block, and only within
    `edge` (share of the shorter side) of the page's border: the edge lines all touched it, while a rule printed in
    the margin (a red rule under a chapter title, ch.11 p. 1) sat a tenth of the page in and was taken too. A line is a dark
    mark thinner than .15 glyph height on average and longer than 1.5 glyphs (an L counts its two arms), or a row of
    such thin pieces that runs 3 glyphs or more; a heading, a page number or a dash is neither. On a half of a
    spread the spine side is left alone. Returns a boolean
    mask (same size as the image) of the marks to wipe; empty when the page has no text block."""
    g = view_img if view_img.ndim == 2 else cv2.cvtColor(view_img, cv2.COLOR_BGR2GRAY)
    h, w = g.shape
    out = np.zeros((h, w), bool)
    if not part.get("text"):
        return out
    t = [round(v * s) for v in part["text"]]
    m = g < dark
    ch = char_height(g < 160) or max(8, h // 60)
    py, px = round(pad * h), round(pad * w)
    inner = np.zeros((h, w), bool)
    inner[max(0, t[1] - py):t[3] + py, max(0, t[0] - px):t[2] + px] = True
    marg = (m & ~inner).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(marg, connectivity=8)
    thin = .15 * ch
    take = np.zeros(n, bool)
    pieces = []
    e = edge * min(h, w)
    # never the spine side of a half of a spread: the first glyphs at the spine, broken up in the shadow, sit at
    # that border too (test book 2009, 2026-11-30: most marks there were along the fold)
    left_ok, right_ok = part.get("side") != "R", part.get("side") != "L"
    for i in range(1, n):
        x, y, bw, bh, area = st[i]
        near = [y, h - (y + bh)] + ([x] if left_ok else []) + ([w - (x + bw)] if right_ok else [])
        if min(near) > e:
            continue                                                       # away from the border: printed
        length = bw + bh if min(bw, bh) > 2 * thin else max(bw, bh)        # an L: both arms
        if area / max(1, length) > thin:
            continue                                                       # thick: a glyph or a blot
        if length >= 1.5 * ch:
            take[i] = True
        elif min(bw, bh) <= 2 * thin:
            pieces.append(i)
    # rows (columns) of thin pieces: a broken line
    for horiz in (True, False):
        ps = [i for i in pieces if (st[i, 2] >= st[i, 3]) == horiz]
        key = (lambda i: st[i, 1] + st[i, 3] / 2) if horiz else (lambda i: st[i, 0] + st[i, 2] / 2)
        for i in ps:
            same = [j for j in ps if abs(key(j) - key(i)) <= thin * 2]
            lo = min(st[j, 0] if horiz else st[j, 1] for j in same)
            hi = max((st[j, 0] + st[j, 2]) if horiz else (st[j, 1] + st[j, 3]) for j in same)
            if len(same) >= 3 and hi - lo >= 3 * ch:
                take[i] = True
    return take[lab] & (marg > 0)


def clear_edges(view_img, part, s=1.0):
    """White over the page's physical edge lines (edge_lines). Returns the image (a copy if changed)."""
    m = edge_lines(view_img, part, s)
    if not m.any():
        return view_img
    out = view_img.copy()
    out[m] = 255
    return out


def page_map(part, page, src_w, src_h):
    """The affine (a, b, c, d, e, f) from a point of the scan (as analysed) to the output page:
    x' = a x + b y + c, y' = d x + e y + f. Only for parts without dewarp (a dewarped page has no affine map)."""
    if part.get("dewarp") or part.get("sv600"):
        raise ValueError("a dewarped page has no affine map")
    w = part["x1"] - part["x0"]
    M = straighten_matrix(w, src_h, part["angle"], part.get("shear", 0.0)).copy()
    M[:, 2] += M[:, :2] @ [-part["x0"], 0]                 # the half starts at x0
    M[:, 2] -= part["box"][:2]                               # trimmed to the paper
    r, (px, py) = page["r"], page["pos"]
    A = M * r
    A[:, 2] += (px, py)
    return [float(v) for v in A.ravel()]


GRID_STEP = 32           # source pixels between the points of a dewarped page's grid (a third of a glyph at 600 dpi)


def dewarp_grid(gray, part, step=GRID_STEP):
    """For a dewarped part: where the points of a regular grid on the scan (every `step` pixels, from 0 to the last
    multiple of step at or past the edge) land on the dewarped half, (ny, nx, 2) in that half's pixels. The dewarp
    is measured again on the scan as analysed (gray), as cut does, unless the part carries the analysis' tables
    (dewarp["maps"] = (map_x, map_y): analyse(maps=True)). layout_images places it with place_grid; a point
    in between is found bilinearly from the four around it (the warp is smooth: within a pixel, see the tests)."""
    from .geometry import _invert_map
    H, W = gray.shape
    spine = "right" if part["side"] == "L" else "left"
    if isinstance(part["dewarp"].get("maps"), tuple):
        mx, my = part["dewarp"]["maps"]
    else:
        _, mx, my, _ = dw.dewarp(_half(gray, part), spine, vertical=part["dewarp"].get("vertical", True),
                                 **DEWARP_METHOD)
    xs, ys = np.arange(0, W + step, step), np.arange(0, H + step, step)
    gx, gy = np.meshgrid(xs, ys)
    M = straighten_matrix(part["x1"] - part["x0"], H, part["angle"], part.get("shear", 0.0))
    pts = np.c_[gx.ravel() - part["x0"], gy.ravel()] @ M[:, :2].T + M[:, 2]
    g = _invert_map((mx, my), pts).reshape(len(ys), len(xs), 2)
    # the last column / row lies past the scan, where the warp's strongest stretch (at the spine) carried on too far
    # (2009 160_L: 115 px for a 32 px step): carried on from the two inside it, so the cell up to the edge is straight
    if xs[-1] > W - 1 and len(xs) > 2:
        g[:, -1] = 2 * g[:, -2] - g[:, -3]
    if ys[-1] > H - 1 and len(ys) > 2:
        g[-1] = 2 * g[-2] - g[-3]
    return g


def place_grid(grid, part, page):
    """dewarp_grid's points on the output page, and the affine (a..f) that fits them best (least squares)."""
    r, (px, py) = page["r"], page["pos"]
    out = (grid - np.asarray(part["box"][:2], float)) * r + (px, py)
    return out


def fit_affine(grid_out, step=GRID_STEP):
    """The affine (a, b, c, d, e, f) closest to a grid of output points on the regular source grid."""
    ny, nx, _ = grid_out.shape
    gx, gy = np.meshgrid(np.arange(nx) * step, np.arange(ny) * step)
    A = np.c_[gx.ravel(), gy.ravel(), np.ones(gx.size)]
    cx, *_ = np.linalg.lstsq(A, grid_out[..., 0].ravel(), rcond=None)
    cy, *_ = np.linalg.lstsq(A, grid_out[..., 1].ravel(), rcond=None)
    return [float(v) for v in (*cx, *cy)]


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
