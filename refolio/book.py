"""A scanned book PDF in, an easier-to-read PDF out.

By default (layout.py) spreads are split into pages, each straightened, trimmed and placed on one standard paper size
for the book (2026-11-28: the user wants spreads split and pages shaped). With layout=False each page keeps its scan as
it is (no split, same resolution and page size). Either way the brightness: grain smoothing (illum.clean: non-local
means on the shadow-normalized page) and illum.view (no binding shadow, white paper, black ink). Page curl near the spine is flattened (dewarp) where it is visible. Pages
are written as JPEG (grey, or colour when the page has colour) straight into a small PDF writer.
"""
import json
import multiprocessing
import os
import time
import zlib
from concurrent.futures import ProcessPoolExecutor

import cv2
import numpy as np

from .paths import default_workers
from . import pdfio
from .i18n import t
from .illum import clean, has_colour, is_grey, view, view_color



def page_info(pdf):
    """[(width_pt, height_pt, rotate)] for every page."""
    return pdfio.page_info(pdf)


def page_image(pdf, page, dpi=300):
    """The scan of one page as stored (colour kept); a page made of several images is rendered at `dpi`."""
    return pdfio.page_image(pdf, page, dpi=dpi)


PHOTO_FLAT = .005   # share of a page in flat mid-tone (photo-like) above which compact keeps the page as JPEG


def _photo(g):
    """A grey page with continuous-tone areas: the share of pixels in 40..215 whose 5x5 neighbourhood is all in
    40..215, on the page shrunk to about 600 pixels wide (5 pixels: 1/120 of the width). Glyph edges are thin and a printed photo's halftone breaks up too; a smooth grey area does not. METI 1967..2009,
    1066 pages: text pages at most .0025, the photo advertisement (1967 index_2_L) .014."""
    f = max(1, g.shape[1] // 600)
    s = cv2.resize(g, (g.shape[1] // f, g.shape[0] // f), interpolation=cv2.INTER_AREA) if f > 1 else g
    mid = ((s > 40) & (s < 215)).astype(np.uint8)
    return cv2.erode(mid, np.ones((5, 5), np.uint8)).mean() > PHOTO_FLAT


def _encode(out, quality, compact=False, fast=False):
    """(w, h, kind, data) of a page for write_pdf. compact: a grey page without smooth grey areas (_photo) is written
    in 4 tones (0, 85, 170, 255; 2 bits, zlib) instead of JPEG: METI 2009, 36 dense pages, 588 -> 181 KB a page, and
    the glyphs look the same on screen (the cleanup already made the paper white and the ink black).
    fast: zlib level 6 instead of 9 (12-08, METI 2009 10 pages: 2.06 -> 0.21 s, 7% larger; the same pixels)."""
    h, w = out.shape[:2]
    if compact and out.ndim == 2 and not _photo(out):
        packed = zlib.compress(_tones(out).tobytes(), 6 if fast else 9)
        if compact == "ocr":                                 # the page in full tones, for the text layer only
            return w, h, 4, packed, cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()
        return w, h, 4, packed
    return w, h, out.ndim, cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()


def _tones(out):
    """The 4 tones of _encode compact (0, 85, 170, 255) as 2-bit values, packed 4 to a byte, most significant first."""
    h, w = out.shape
    q = ((out.astype(np.uint16) * 3 + 127) // 255).astype(np.uint8)
    q = np.pad(q, ((0, 0), (0, -w % 4)))
    return (q[:, 0::4] << 6) | (q[:, 1::4] << 4) | (q[:, 2::4] << 2) | q[:, 3::4]


def write_png_tones(path, out, level=9):
    """A grey page as a PNG of 2-bit grey (the 4 tones of _encode compact; a PNG reader shows them as 0, 85, 170,
    255): a third of the JPEG's size on a cleaned page (METI 2003: about 1068 -> 247 KB a page). OpenCV writes no
    2-bit PNG, so the file is written here."""
    import struct
    h, w = out.shape
    packed = _tones(out)
    raw = np.empty((h, packed.shape[1] + 1), np.uint8)
    raw[:, 0] = 0                                            # filter: none
    raw[:, 1:] = packed

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    with open(path, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 2, 0, 0, 0, 0))
                 + chunk(b"IDAT", zlib.compress(raw.tobytes(), level)) + chunk(b"IEND", b""))


def _one(job):
    """A page with colour (highlighter, figures) stays in colour (view_color); other pages become grey. A black-and-
    white page (1-bit scan) is kept as it is, as 1 bit. A page with an accepted super-resolution image (a PNG made by
    _super_resolve) is made from that image instead of the scan."""
    pdf, page, quality, bits = job[:4]
    sr_png = job[4] if len(job) > 4 else None
    compact = job[5] if len(job) > 5 else False
    fast = job[6] if len(job) > 6 else False
    cv2.setNumThreads(1)
    im = cv2.imread(sr_png, cv2.IMREAD_COLOR) if sr_png else page_image(pdf, page)
    if bits:
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) >= 128
        return g.shape[1], g.shape[0], 1, zlib.compress(np.packbits(g, axis=1).tobytes(), 9)
    if has_colour(im):
        out = view_color(im, fast=fast)
    else:
        out = view(clean(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), fast=fast))
    return _encode(out, quality, compact, fast)


def _scan(pdf, page, rot, color, sr_png=None):
    """A scan as shown on screen (PDF /Rotate applied). The stored image is turned here; a page made of several
    images is rendered by PDFium, which turns it already."""
    from .layout import orient
    if sr_png:
        im = cv2.imread(sr_png, cv2.IMREAD_COLOR if color else cv2.IMREAD_GRAYSCALE)
        return orient(im, rot)
    try:
        return orient(pdfio.page_image(pdf, page, color=color, strict=True), rot)
    except RuntimeError:
        return pdfio.page_image(pdf, page, color=color)


def _analyse_one(job):
    """job[7], a folder: a dewarped part's tables are stored there (<page>_<n>.npz) for _page_one, which then
    does not measure the curl again (12-08: half the dewarp time, the same pixels)."""
    pdf, page, rot, split, prior, dewarp = job[:6]
    overhead = job[6] if len(job) > 6 else "auto"
    keep = job[7] if len(job) > 7 else None
    cv2.setNumThreads(1)
    from .layout import SPREAD_ASPECT, analyse, analyse_sv600
    gray = _scan(pdf, page, rot, False)
    a = None
    if overhead != "off" and split != "off" and gray.shape[1] / gray.shape[0] > SPREAD_ASPECT:
        from .sv600 import is_sv600
        if overhead == "on" or is_sv600(gray):
            a = analyse_sv600(_scan(pdf, page, rot, True), dewarp, maps=bool(keep))
    if a is None:
        a = analyse(gray, split, prior, dewarp, maps=bool(keep))
    for n, p in enumerate(a["parts"]):
        if p.get("dewarp") and "maps" in p["dewarp"]:
            mx, my = p["dewarp"].pop("maps")
            f = os.path.join(keep, f"{page}_{n}.npz")
            np.savez(f, mx=mx, my=my)
            p["dewarp"]["maps"] = f
    return a


def _page_one(job):
    """One output page: cut out of its scan (layout.cut), brightness as in _one (colour kept, grey cleaned with the
    grain wiped off the paper, 1 bit kept as 1 bit), placed on the book's paper size (layout.put)."""
    from .layout import clear_edges, clear_ground, clear_outer, cut, put
    pdf, page, rot, width, part, placed, quality, bits, sr_png = job[:9]
    compact = job[9] if len(job) > 9 else False
    fast = job[10] if len(job) > 10 else False
    cv2.setNumThreads(1)
    im = _scan(pdf, page, rot, True, sr_png)
    if not part.get("hand") and is_grey(im):     # a grey scan: cut on one channel, the same pixels (illum.is_grey)
        im = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    s = im.shape[1] / width
    base = _scan(pdf, page, rot, False) if part.get("dewarp") and "maps" not in part["dewarp"] else None
    crop = cut(im, part, s, base=base)
    if bits:
        g = put(crop if crop.ndim == 2 else cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), placed, s) >= 128
        return g.shape[1], g.shape[0], 1, zlib.compress(np.packbits(g, axis=1).tobytes(), 9)
    hand = None
    if part.get("hand"):                 # an SV600 page held by hand: measured without it, then white (not on print)
        from .layout import HAND_ON_PRINT
        from .sv600 import hand as find_hand, without_hand
        # on print or not is the analysis' call (the one reported by plan's hand_check): on the cut page the
        # straightening's corners leave the dark lines of the page-edge stack free of the image edge, and they
        # passed for print beside a thumb (2023 index p. 1: 194 px clear when analysed, 1 px on the cut page)
        hand = find_hand(crop, s)[0] if part["hand"]["clearance"] > HAND_ON_PRINT else None
        if hand is not None:
            crop = without_hand(crop, hand)
    if crop.ndim == 3 and has_colour(crop):
        v = view_color(crop, fast=fast)
    else:
        v = view(clean(crop if crop.ndim == 2 else cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), paper=True, fast=fast))
    if hand is not None:
        v[hand] = 255
    out = put(clear_edges(clear_outer(clear_ground(v), part, s), part, s), placed, s)
    return _encode(out, quality, compact, fast)


def bilevel_pages(pdf):
    """Pages whose only image is 1 bit (a black-and-white scan, e.g. CCITT): nothing to gain, and as grey JPEG they
    would be several times larger (a 52-page book with 37 such pages: 8 MB -> 52 MB)."""
    return pdfio.bilevel_pages(pdf)


FONT_IDS = dict(fh=3, fv=4, cid=5, desc=6, file=7, tounicode=8, gidmap=9)


def write_pdf(path, pages, text=False):
    """pages: iterable of (width_px, height_px, kind, data, (width_pt, height_pt, rotate)[, lines]); kind 1 = packed
    1-bit rows (zlib), 2 = grey JPEG, 3 = colour JPEG, 4 = packed 2-bit grey rows (zlib, _encode compact).
    text=True: each page may carry OCR lines (textlayer.Layer), drawn invisibly over the image; the fonts are
    written at the end, when every character is known."""
    offs, n = [], 0
    layer = None
    if text:
        from .textlayer import Layer
        layer = Layer()
    with open(path, "wb") as fh:
        def obj(body):
            offs.append(fh.tell())
            fh.write(f"{len(offs)} 0 obj\n".encode() + body + b"\nendobj\n")

        def replace(num, body):                              # an object reserved at the start, written now
            offs[num - 1] = fh.tell()
            fh.write(f"{num} 0 obj\n".encode() + body + b"\nendobj\n")
        fh.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        obj(b"<< /Type /Catalog /Pages 2 0 R >>")
        obj(b"")                                             # page tree, filled in at the end
        if layer:
            for _ in FONT_IDS:
                obj(b"null")                                 # fonts, filled in at the end
        kids = []
        for page in pages:
            w, h, ch, jpg, (pw, ph, rot) = page[:5]
            lines = page[5] if len(page) > 5 else None
            n += 1
            cs = "/DeviceRGB" if ch == 3 else "/DeviceGray"
            bpc, flt = {1: (1, "/FlateDecode"), 4: (2, "/FlateDecode")}.get(ch, (8, "/DCTDecode"))  # packed rows, zlib
            obj(f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} /ColorSpace {cs} "
                f"/BitsPerComponent {bpc} /Filter {flt} /Length {len(jpg)} >>\nstream\n".encode() + jpg + b"\nendstream")
            img = len(offs)
            draw = f"q {pw:.2f} 0 0 {ph:.2f} 0 0 cm /Im0 Do Q".encode()
            fonts = ""
            if layer and lines:
                draw += b"\n" + layer.page_ops(lines, w, h, pw, ph).encode()
                fonts = f" /Font << /FH {FONT_IDS['fh']} 0 R /FV {FONT_IDS['fv']} 0 R >>"
                body = zlib.compress(draw, 6)
                obj(f"<< /Length {len(body)} /Filter /FlateDecode >>\nstream\n".encode() + body + b"\nendstream")
            else:
                obj(f"<< /Length {len(draw)} >>\nstream\n".encode() + draw + b"\nendstream")
            cont = len(offs)
            obj(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {pw:.2f} {ph:.2f}] /Rotate {rot} "
                f"/Resources << /XObject << /Im0 {img} 0 R >>{fonts} >> /Contents {cont} 0 R >>".encode())
            kids.append(len(offs))
        if layer:
            for num, body in layer.objects(FONT_IDS).items():
                replace(num, body)
        tree = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {n} >>".encode()
        replace(2, tree)
        xref = fh.tell()
        fh.write(f"xref\n0 {len(offs) + 1}\n0000000000 65535 f \n".encode())
        fh.write(b"".join(f"{o:010d} 00000 n \n".encode() for o in offs))
        fh.write(f"trailer\n<< /Size {len(offs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return n


def unpack_tones(data, w, h):
    """The grey image of a kind-4 page (_encode compact)."""
    p = np.frombuffer(zlib.decompress(data), np.uint8).reshape(h, -1)
    q = np.stack([(p >> k) & 3 for k in (6, 4, 2, 0)], axis=2).reshape(h, -1)[:, :w]
    return (q * 85).astype(np.uint8)


def _ocr_image(path, w, h, ch, data, full=None):
    """The page as the OCR sees it: the pixels written into the PDF, or for a page written in 4 tones (compact) the
    page before its tones were reduced (full: JPEG)."""
    if full is not None:
        with open(path + ".jpg", "wb") as fh:
            fh.write(full)
    elif ch == 1:
        bits = np.unpackbits(np.frombuffer(zlib.decompress(data), np.uint8).reshape(h, -1), axis=1)[:, :w]
        cv2.imwrite(path + ".png", (bits * 255).astype(np.uint8))
    elif ch == 4:
        cv2.imwrite(path + ".png", unpack_tones(data, w, h))
    else:
        with open(path + ".jpg", "wb") as fh:
            fh.write(data)


def _super_resolve(src, info, bits, out_dir, below, target, report):
    """Super-resolution of the low-resolution grey pages, one at a time (it runs on the GPU): x4 with Real-ESRGAN on
    the flattened page, the scan kept where the binding shadow is deep (sr.upscale_shaded), kept only if glyph_guard finds every glyph of the scan unchanged, then resized to `target` dpi and saved as PNG.
    Returns ({page: png}, stats). Colour pages, 1-bit pages and pages at `below` dpi or more are left as scanned.
    If the engine fails (no usable GPU), the remaining pages are left as scanned and the error is reported."""
    from . import sr
    from .illum import has_colour
    images = pdfio.image_info(src)
    todo = []
    for i, ((pw, ph, _), (n, _bpp, size)) in enumerate(zip(info, images)):
        if n == 1 and size and i + 1 not in bits and size[0] / (pw / 72) < below:
            todo.append((i + 1, size[0] / (pw / 72)))
    stats = dict(accepted=0, rejected=0, skipped=len(info) - len(todo), error=None, rejected_pages=[])
    out = {}
    for k, (page, dpi) in enumerate(todo):
        report(k, len(todo), "sr")
        im = page_image(src, page)
        if has_colour(im):
            stats["skipped"] += 1
            continue
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        try:
            u = sr.upscale_shaded(g, 4)
        except Exception as e:                               # noqa: BLE001 - leave the rest as scanned
            stats["error"] = str(e)
            stats["skipped"] += len(todo) - k
            break
        _worst, _n, bad = sr.glyph_guard(g, u)
        if bad:
            stats["rejected"] += 1
            stats["rejected_pages"].append(page)
            continue
        f = min(4.0, target / dpi)
        h, w = g.shape
        u = cv2.resize(u, (round(w * f), round(h * f)), interpolation=cv2.INTER_AREA)
        path = os.path.join(out_dir, f"sr{page:05d}.png")
        cv2.imwrite(path, u)
        out[page] = path
        stats["accepted"] += 1
    report(len(todo), len(todo), "sr")
    return out, stats


def process_pdf(src, dst, workers=None, quality=80, progress=None, ocr=False, ocr_device="auto",
                sr=False, sr_below=300, sr_target=400, stats=None, layout=True, split="auto", size="auto",
                dpi=400, binding="left", dewarp="auto", compact=True, overhead="auto", fast=False, gpu=False):
    """src PDF -> dst PDF (written in place; the caller moves it). Returns the number of pages written. A
    black-and-white page is kept as 1 bit (80: 1970 本省 130MB -> 121MB (90: 158MB), still clean).
    layout=True: spreads are split into pages, each page straightened, trimmed and placed on one standard paper
    size for the whole book (layout.py; split auto|on|off, size auto|a4|b5|..., dpi: the highest output
    resolution, binding left|right: which page of a spread comes first, dewarp auto|on|off: page curl near the
    spine, overhead auto|on|off: spreads scanned from above on a black ground, as by the ScanSnap SV600 (sv600.py:
    each page straightened between its curved edges, hands white; auto: sv600.is_sv600). layout=False: every scan
    stays one page
    as it is (same size and resolution), only the brightness changes.
    progress(done, total, stage) is called as scans are looked at ("analyse"), super-resolved ("sr"), pages made
    ("pages") and read ("ocr").
    compact (default True): grey pages in 4 tones instead of JPEG (_encode; about a third of the size).
    fast=True: speed first: no NLM denoising (illum.clean / view_color fast=True; glyphs unchanged, some grain left).
    gpu=True: grey pages' NLM on the GPU (gpu.nlm; REFOLIO_GPU=1 for the worker processes). False: on the CPU.
    ocr=True: the pages as written are read by NDLOCR-Lite and get an invisible text layer.
    sr=True: grey pages scanned below sr_below dpi are super-resolved to sr_target dpi where the glyph guard passes
    (_super_resolve). stats: a dict that receives {"sr": ...} and {"layout": ...}."""
    import tempfile
    os.environ["REFOLIO_GPU"] = "1" if gpu else "0"           # read by illum._nlm here and in the workers (spawned)
    info = page_info(src)
    bits = bilevel_pages(src)
    workers = workers or default_workers()

    def report(i, n, stage):
        if progress:
            progress(i, n, stage)
    pool = lambda: ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn"))  # noqa: E731
    with tempfile.TemporaryDirectory() as srdir:
        pngs = {}
        if sr:
            pngs, st = _super_resolve(src, info, bits, srdir, sr_below, sr_target, report)
            if stats is not None:
                stats["sr"] = st
        # compact pages are read for the text layer before their tones are reduced: in 4 tones NDLOCR-Lite found 13
        # of 470 METI truth names fewer on a flatbed scan (2023 特許庁 148-157), 22 of 413 fewer on the SV600 one
        if compact and ocr:
            compact = "ocr"
        if not layout:
            jobs = [(src, i + 1, quality, i + 1 in bits, pngs.get(i + 1), compact, fast) for i in range(len(info))]
            return _make(dst, _one, jobs, info, pool, report, ocr, ocr_device)
        from .layout import SPREAD_ASPECT, plan
        # what most scans of the book are, from the page sizes alone: a book scanned page by page (most scans
        # upright) keeps a sideways scan as one page unless it shows two pages (layout.is_spread)
        wide = [((ph if rot % 180 else pw) / (pw if rot % 180 else ph)) > SPREAD_ASPECT for pw, ph, rot in info]
        prior = "spread" if sum(wide) * 2 >= len(wide) else "single"
        analyses = []
        with pool() as ex:
            for i, a in enumerate(ex.map(_analyse_one, [(src, i + 1, rot, split, prior, dewarp, overhead, srdir)
                                                        for i, (_, _, rot) in enumerate(info)])):
                analyses.append(a)
                report(i + 1, len(info), "analyse")
        # resolution as shown: the image width over the page width (turned by /Rotate)
        dpis = [a["w"] / ((ph if rot % 180 else pw) / 72) for a, (pw, ph, rot) in zip(analyses, info)]
        pages, linfo = plan(analyses, dpis, size, dpi, binding)
        if stats is not None:
            stats["layout"] = linfo
        jobs = [(src, p["scan"] + 1, info[p["scan"]][2], analyses[p["scan"]]["w"],
                 analyses[p["scan"]]["parts"][p["part"]], p, quality, p["scan"] + 1 in bits, pngs.get(p["scan"] + 1),
                 compact, fast)
                for p in pages]
        out_info = [(p["page_pt"][0], p["page_pt"][1], 0) for p in pages]
        return _make(dst, _page_one, jobs, out_info, pool, report, ocr, ocr_device)


def _make(dst, fn, jobs, info, pool, report, ocr, ocr_device):
    """fn(job) -> (w, h, kind, data) per output page; info: (width_pt, height_pt, rotate) per output page."""
    import tempfile
    # spawn, not fork: PDFium (pypdfium2) is open in this process and a forked child deadlocks in it (2026-11-27)
    if not ocr:
        with pool() as ex:
            def pages(res):
                for i, (w, h, ch, jpg) in enumerate(res):
                    yield w, h, ch, jpg, info[i]
                    report(i + 1, len(info), "pages")
            return write_pdf(dst, pages(ex.map(fn, jobs)))
    from . import ocr as ocrmod
    with tempfile.TemporaryDirectory() as d:
        res = []
        with pool() as ex:
            for i, r in enumerate(ex.map(fn, jobs)):
                res.append(r[:4])
                _ocr_image(os.path.join(d, f"p{i + 1:05d}"), *r)
                report(i + 1, len(info), "pages")
        text = ocrmod.recognize_dir(d, progress=lambda k, n: report(k, n, "ocr"), device=ocr_device)
    return write_pdf(dst, ((w, h, ch, data, info[i], text.get(f"p{i + 1:05d}", []))
                           for i, (w, h, ch, data) in enumerate(res)), text=True)


def inbox(in_dir, out_dir, staging, settle=120, log=print):
    """Process every PDF in in_dir that has not changed for `settle` seconds: the result is made in `staging` (outside
    the synced folder, so half-written files never sync) and moved to out_dir under the same name; the input goes to
    in_dir/done/ (in_dir/failed/ with a note on error)."""
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(staging, exist_ok=True)
    for name in sorted(os.listdir(in_dir)):
        src = os.path.join(in_dir, name)
        if name.startswith(".") or not name.lower().endswith(".pdf") or not os.path.isfile(src):
            continue
        if time.time() - os.path.getmtime(src) < settle:
            continue                                         # still arriving through the sync
        tmp = os.path.join(staging, name)
        t0 = time.time()
        try:
            n = process_pdf(src, tmp)
            os.replace(tmp, os.path.join(out_dir, name))     # staging must be on the same disk (an atomic move)
            os.makedirs(os.path.join(in_dir, "done"), exist_ok=True)
            os.replace(src, os.path.join(in_dir, "done", name))
            log(t("{name}: {n|# page|# pages}, {s} s", name=name, n=n, s=f"{time.time() - t0:.0f}"))
        except Exception as e:                               # noqa: BLE001 - one bad PDF must not stop the inbox
            os.makedirs(os.path.join(in_dir, "failed"), exist_ok=True)
            os.replace(src, os.path.join(in_dir, "failed", name))
            open(os.path.join(in_dir, "failed", name + ".txt"), "w", encoding="utf-8").write(f"{type(e).__name__}: {e}\n")
            if os.path.exists(tmp):
                os.remove(tmp)
            log(t("{name}: failed: {error}", name=name, error=e))



def image_dpi(path):
    """The resolution stored in a JPEG (JFIF density) or PNG (pHYs), or None."""
    with open(path, "rb") as fh:
        head = fh.read(64)
    if head[:4] == b"\xff\xd8\xff\xe0" and head[6:11] == b"JFIF\x00" and head[13] in (1, 2):
        d = int.from_bytes(head[14:16], "big")
        return d * 2.54 if head[13] == 2 else float(d)
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        with open(path, "rb") as fh:
            data = fh.read(1 << 16)
        k = data.find(b"pHYs")
        if k > 0 and data[k + 12] == 1:
            return int.from_bytes(data[k + 4:k + 8], "big") * .0254
    return None


LAYOUT_MARGIN = .05


def _image_side(path):
    stem = os.path.splitext(os.path.basename(path))[0]
    return "L" if stem.endswith("_L") else "R" if stem.endswith("_R") else "S"


def _clean_page(crop, part):
    """The brightness and cleanup of _page_one on a trimmed page; also the ink (< 128 after view) it wiped."""
    from .layout import clear_edges, clear_ground, clear_outer, clear_spine
    colour = crop.ndim == 3 and has_colour(crop)
    v = view_color(crop) if colour else view(clean(crop if crop.ndim == 2 else cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY),
                                                   paper=True))
    c = clear_edges(clear_spine(clear_outer(clear_ground(v), part), part), part)
    gray = lambda a: a if a.ndim == 2 else cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)   # noqa: E731
    return c, int(((gray(v) < 128) & (gray(c) >= 128)).sum()), colour


def _layout_analyse(job):
    """Pass 1 of layout_images: analyse, cut and clean one page image; the cleaned page goes to `tmp` (PNG) and its
    marks' box into the part (ink), so the plan keeps every mark on the paper."""
    path, side, deskew, tmp, plain, dewarp = job
    cv2.setNumThreads(1)
    from .layout import analyse, cut, dewarp_grid, ink_box
    im = cv2.imread(path, cv2.IMREAD_COLOR)
    if im is None:
        raise OSError(t("cannot read the image {path}", path=path))
    gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    # pages cut out by hand lie askew more than a scan's halves: their scanner ground starts further in
    # the curl is measured once: the analysis' tables cut the page and make its grid (12-08; before, cut and
    # dewarp_grid measured it again on the half straightened by the rounded angle, a few pixels off the analysis)
    a = analyse(gray, side=side, dewarp=dewarp if side in ("L", "R") else "off", deskew=deskew, margin=LAYOUT_MARGIN,
                maps=True)
    part = a["parts"][0]
    # a grey scan (all METI pages but a few) is cut on one channel, not three: the same pixels (illum.is_grey)
    crop = cut(gray if is_grey(im) else im, part, base=gray)
    if part.get("dewarp"):
        np.save(tmp[:-4] + "_grid.npy", dewarp_grid(gray, part))
        del part["dewarp"]["maps"]                           # 2 MB: not sent back to the parent
    if plain:
        cv2.imwrite(tmp[:-4] + "_plain.png", crop if crop.ndim == 3 else cv2.cvtColor(crop, cv2.COLOR_GRAY2BGR))
    c, wiped, colour = _clean_page(crop, part)
    cv2.imwrite(tmp, c)
    part["ink"] = ink_box(c, part["side"], part.get("text"))
    return a, wiped, colour


def _layout_page(job):
    """Pass 2: the cleaned page placed on the paper (layout.put); also the ink left outside the paper (all of it, and
    the part inside the box of the page's marks: 0 unless a mark was missed)."""
    from .layout import put
    tmp, dst, part, placed, quality, plain_dst = job[:6]
    compact = job[6] if len(job) > 6 else False
    cv2.setNumThreads(1)
    c = cv2.imread(tmp, cv2.IMREAD_UNCHANGED)
    out = put(c, placed)
    g = c if c.ndim == 2 else cv2.cvtColor(c, cv2.COLOR_BGR2GRAY)
    r, (px, py), (cw, ch) = placed["r"], placed["pos"], placed["canvas"]
    ys, xs = np.nonzero(g < 128)
    X, Y = xs * r + px, ys * r + py
    off = (X < 0) | (X >= cw) | (Y < 0) | (Y >= ch)
    boxes = [b for b in (part.get("text"), part.get("ink")) if b]
    inside = np.zeros_like(off)
    for b in boxes:
        inside |= (xs >= b[0]) & (xs < b[2]) & (ys >= b[1]) & (ys < b[3])
    # compact: a grey page in 4 tones (PNG, the name's extension .png), from these pixels, not from a JPEG; a page with
    # smooth grey areas (_photo) stays JPEG, as in make --compact
    if compact and out.ndim == 2 and not _photo(out):
        write_png_tones(os.path.splitext(dst)[0] + ".png", out)
    else:
        cv2.imwrite(dst, out, [cv2.IMWRITE_JPEG_QUALITY, quality])
    os.remove(tmp)
    if plain_dst:                                            # the same page as scanned, on the same place
        src = tmp[:-4] + "_plain.png"
        # always JPEG, compact or not: in 4 tones the glyphs in the binding shadow broke up (METI 2009 84_R「1.」,
        # 12-09), the scan's paper being grey there
        cv2.imwrite(plain_dst, put(cv2.imread(src, cv2.IMREAD_UNCHANGED), placed), [cv2.IMWRITE_JPEG_QUALITY, quality])
        os.remove(src)
    return int(off.sum()), int((off & inside).sum())


def layout_images(paths, out_dir, size="auto", dpi=400, src_dpi=None, deskew=True, binding="left", quality=90,
                  workers=None, progress=None, plain_dir=None, dewarp="off", grid_dir=None, gpu=False, compact=False):
    """Page images already cut out of spreads (names ending in _L / _R: left / right page; others single pages) ->
    the same pages on one paper size for the book, as JPEGs of the same names in out_dir. No split and no dewarp, so
    each page's map is affine: returns (rows, info), a row per image with name, src_w, src_h, out_w, out_h and a..f
    (out = [[a b] [d e]] src + [c f], in pixels), the ink pixels the cleanup wiped (wiped) and the ink left outside
    the paper size (lost, in source pixels; lost_text: of it, inside the text block or the box of the page's
    marks, which plan keeps on the paper: 0 unless something went wrong). src_dpi: the scans' resolution when the
    files do not say. plain_dir: also the pages as scanned (only cut, straightened and placed: no cleanup), pixel
    for pixel on the same place, so one map row serves both (a そのまま view beside the cleaned one).
    dewarp auto|on: as in make, the page curl at the spine of _L / _R pages is flattened where it is visible: the
    squeezed glyphs are widened back, and lines that bend by .3 glyph or more are straightened (dewarp._vertical_field;
    0.1.4 left them bent: its fit made straight lines wavy, METI 2019 92_L 企画係長). Such a page's map is not affine:
    its row names a grid file (grid: JSON in grid_dir, default out_dir/grid) with the output point of every GRID_STEP-th source pixel (x: [row][column], y likewise; a point in between, bilinearly), and its
    a..f are the closest affine, for a reader that does not use the grid.
    gpu: the grain smoothing on the GPU (as process_pdf's gpu).
    compact: grey pages as 2-bit PNGs in 4 tones (write_png_tones; the same names with .png), about a quarter of the
    JPEG's size; a page with photo-like grey areas (_photo) stays JPEG; the plain pages stay JPEG.
    The map and the grids do not change."""
    from .layout import GRID_STEP, fit_affine, page_map, place_grid, plan
    workers = workers or default_workers()
    os.environ["REFOLIO_GPU"] = "1" if gpu else "0"           # read by illum._nlm here and in the workers (spawned)
    dpis = []
    for p in paths:
        d = image_dpi(p) or src_dpi
        if not d:
            raise RuntimeError(t("{path} does not say its resolution (give --src-dpi)", path=p))
        dpis.append(float(src_dpi or d))
    os.makedirs(out_dir, exist_ok=True)
    if plain_dir:
        os.makedirs(plain_dir, exist_ok=True)
    pool = lambda: ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn"))  # noqa: E731
    import tempfile
    with tempfile.TemporaryDirectory() as tmp, pool() as ex:
        pngs = [os.path.join(tmp, f"{i:05d}.png") for i in range(len(paths))]
        analyses, wiped, colour = [], [], []
        jobs = [(p, _image_side(p), deskew, pngs[i], bool(plain_dir), dewarp) for i, p in enumerate(paths)]
        for i, (a, wp, col) in enumerate(ex.map(_layout_analyse, jobs)):
            analyses.append(a); wiped.append(wp); colour.append(col)
            if progress:
                progress(i + 1, len(paths), "analyse")
        pages, info = plan(analyses, dpis, size, dpi, binding)
        pages.sort(key=lambda d: d["scan"])
        stem = lambda j: os.path.splitext(os.path.basename(paths[j]))[0] + ".jpg"   # noqa: E731
        jobs = [(pngs[p["scan"]], os.path.join(out_dir, stem(p["scan"])), analyses[p["scan"]]["parts"][0], p, quality,
                 os.path.join(plain_dir, stem(p["scan"])) if plain_dir else None, compact) for p in pages]
        rows = []
        for i, ((lost, lost_text), p) in enumerate(zip(ex.map(_layout_page, jobs), pages)):
            j = p["scan"]
            a = analyses[j]
            part = a["parts"][0]
            grid = ""
            if part.get("dewarp"):
                g = place_grid(np.load(pngs[j][:-4] + "_grid.npy"), part, p)
                m = fit_affine(g)
                gdir = grid_dir or os.path.join(out_dir, "grid")
                os.makedirs(gdir, exist_ok=True)
                gname = os.path.splitext(os.path.basename(paths[j]))[0] + ".json"
                grid = os.path.basename(gdir) + "/" + gname                  # relative to the map's folder
                with open(os.path.join(gdir, gname), "w", encoding="utf-8") as fh:
                    json.dump(dict(name=os.path.basename(paths[j]), src_w=a["w"], src_h=a["h"], step=GRID_STEP,
                                   nx=g.shape[1], ny=g.shape[0], x=np.round(g[..., 0], 2).tolist(),
                                   y=np.round(g[..., 1], 2).tolist()), fh, separators=(",", ":"))
            else:
                m = page_map(part, p, a["w"], a["h"])
            rows.append(dict(name=os.path.basename(paths[j]), src_w=a["w"], src_h=a["h"], out_w=p["canvas"][0],
                             out_h=p["canvas"][1], **{k: round(v, 6) for k, v in zip("abcdef", m)},
                             angle=part["angle"], shear=part.get("shear", 0.0), wiped=wiped[j],
                             lost=lost, lost_text=lost_text, colour=int(colour[j]),
                             dewarp=part["dewarp"]["dy"] if part.get("dewarp") else "", grid=grid))
            if progress:
                progress(i + 1, len(pages), "pages")
    return rows, info
