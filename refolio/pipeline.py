"""One spread in, two pages out, each with the record of what was done to it."""
from . import dewarp as dw
from . import pdfio
from .geometry import Record, estimate_skew, rotate
from .gutter import find_split
from .illum import flatten


def pdf_pages(pdf):
    return pdfio.page_count(pdf)


def pdf_image(pdf, page):
    """The embedded scan of one PDF page (1-based), grey, as stored (no re-rendering)."""
    return pdfio.page_image(pdf, page, color=False, strict=True)


def process_spread(gray, source="", split_x=None, deskew=True, do_flatten=False, do_dewarp=False):
    """Returns [(side, image, Record)] for side in ("L", "R"). split_x overrides the automatic split.
    The order is fixed: split -> deskew -> dewarp -> flatten (illumination last: it changes no coordinates)."""
    H, W = gray.shape
    sp = find_split(gray)
    x = sp.x if split_x is None else int(split_x)
    out = []
    for side, (x0, x1) in (("L", (0, x)), ("R", (x, W))):
        rec = Record(source, side)
        rec.crop(x0, 0, x1, H)
        img = gray[:, x0:x1]
        rec.steps[-1]["split"] = sp.to_dict()
        if deskew:
            a = estimate_skew(img)
            if abs(a) >= .05:
                img, M = rotate(img, a)
                rec.affine(M)
                rec.steps[-1]["angle"] = a
        if do_dewarp:
            img2, mx, my, info = dw.dewarp(img, "right" if side == "L" else "left")
            if mx is not None:
                img = img2
                rec.warp(mx, my, "dewarp")
                rec.steps[-1]["info"] = info
        if do_flatten:
            img = flatten(img)
            rec.steps.append(dict(op="flatten"))
        out.append((side, img, rec))
    return out
