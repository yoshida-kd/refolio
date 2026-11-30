"""A scanned book PDF in, an easier-to-read PDF out.

By default (layout.py) spreads are split into pages, each straightened, trimmed and placed on one standard paper size
for the book (2026-11-28: the user wants spreads split and pages shaped). With layout=False each page keeps its scan as
it is (no split, same resolution and page size). Either way the brightness: grain smoothing (illum.clean: non-local
means on the shadow-normalized page) and illum.view (no binding shadow, white paper, black ink). Page curl near the spine is flattened (dewarp) where it is visible. Pages
are written as JPEG (grey, or colour when the page has colour) straight into a small PDF writer.
"""
import multiprocessing
import os
import time
import zlib
from concurrent.futures import ProcessPoolExecutor

import cv2
import numpy as np

from . import pdfio
from .i18n import t
from .illum import clean, has_colour, view, view_color



def page_info(pdf):
    """[(width_pt, height_pt, rotate)] for every page."""
    return pdfio.page_info(pdf)


def page_image(pdf, page, dpi=300):
    """The scan of one page as stored (colour kept); a page made of several images is rendered at `dpi`."""
    return pdfio.page_image(pdf, page, dpi=dpi)


def _one(job):
    """A page with colour (highlighter, figures) stays in colour (view_color); other pages become grey. A black-and-
    white page (1-bit scan) is kept as it is, as 1 bit. A page with an accepted super-resolution image (a PNG made by
    _super_resolve) is made from that image instead of the scan."""
    pdf, page, quality, bits = job[:4]
    sr_png = job[4] if len(job) > 4 else None
    cv2.setNumThreads(1)
    im = cv2.imread(sr_png, cv2.IMREAD_COLOR) if sr_png else page_image(pdf, page)
    if bits:
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) >= 128
        return g.shape[1], g.shape[0], 1, zlib.compress(np.packbits(g, axis=1).tobytes(), 9)
    if has_colour(im):
        out = view_color(im)
    else:
        out = view(clean(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)))
    return out.shape[1], out.shape[0], out.ndim, cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()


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
    pdf, page, rot, split, prior, dewarp = job
    cv2.setNumThreads(1)
    from .layout import analyse
    return analyse(_scan(pdf, page, rot, False), split, prior, dewarp)


def _page_one(job):
    """One output page: cut out of its scan (layout.cut), brightness as in _one (colour kept, grey cleaned with the
    grain wiped off the paper, 1 bit kept as 1 bit), placed on the book's paper size (layout.put)."""
    from .layout import clear_ground, clear_outer, cut, put
    pdf, page, rot, width, part, placed, quality, bits, sr_png = job
    cv2.setNumThreads(1)
    im = _scan(pdf, page, rot, True, sr_png)
    s = im.shape[1] / width
    base = _scan(pdf, page, rot, False) if part.get("dewarp") else None
    crop = cut(im, part, s, base=base)
    if bits:
        g = put(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), placed, s) >= 128
        return g.shape[1], g.shape[0], 1, zlib.compress(np.packbits(g, axis=1).tobytes(), 9)
    if has_colour(crop):
        out = put(clear_outer(clear_ground(view_color(crop)), part, s), placed, s)
    else:
        out = put(clear_outer(clear_ground(view(clean(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), paper=True))), part, s),
                  placed, s)
    return out.shape[1], out.shape[0], out.ndim, cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()


def bilevel_pages(pdf):
    """Pages whose only image is 1 bit (a black-and-white scan, e.g. CCITT): nothing to gain, and as grey JPEG they
    would be several times larger (a 52-page book with 37 such pages: 8 MB -> 52 MB)."""
    return pdfio.bilevel_pages(pdf)


FONT_IDS = dict(fh=3, fv=4, cid=5, desc=6, file=7, tounicode=8, gidmap=9)


def write_pdf(path, pages, text=False):
    """pages: iterable of (width_px, height_px, kind, data, (width_pt, height_pt, rotate)[, lines]); kind 1 = packed
    1-bit rows (zlib), 2 = grey JPEG, 3 = colour JPEG. text=True: each page may carry OCR lines (textlayer.Layer),
    drawn invisibly over the image; the fonts are written at the end, when every character is known."""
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
            bpc, flt = (1, "/FlateDecode") if ch == 1 else (8, "/DCTDecode")     # ch 1: packed 1-bit rows, zlib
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


def _ocr_image(path, w, h, ch, data):
    """The page as the OCR sees it: exactly the pixels written into the PDF."""
    if ch == 1:
        bits = np.unpackbits(np.frombuffer(zlib.decompress(data), np.uint8).reshape(h, -1), axis=1)[:, :w]
        cv2.imwrite(path + ".png", (bits * 255).astype(np.uint8))
    else:
        with open(path + ".jpg", "wb") as fh:
            fh.write(data)


def _super_resolve(src, info, bits, out_dir, below, target, report):
    """Super-resolution of the low-resolution grey pages, one at a time (it runs on the GPU): x4 with Real-ESRGAN,
    kept only if glyph_guard finds every glyph of the scan unchanged, then resized to `target` dpi and saved as PNG.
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
            u = sr.upscale(g, 4)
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
                dpi=400, binding="left", dewarp="auto"):
    """src PDF -> dst PDF (written in place; the caller moves it). Returns the number of pages written. A
    black-and-white page is kept as 1 bit (80: 1970 本省 130MB -> 121MB (90: 158MB), still clean).
    layout=True: spreads are split into pages, each page straightened, trimmed and placed on one standard paper
    size for the whole book (layout.py; split auto|on|off, size auto|a4|b5|..., dpi: the highest output
    resolution, binding left|right: which page of a spread comes first, dewarp auto|on|off: page curl near the
    spine). layout=False: every scan stays one page
    as it is (same size and resolution), only the brightness changes.
    progress(done, total, stage) is called as scans are looked at ("analyse"), super-resolved ("sr"), pages made
    ("pages") and read ("ocr").
    ocr=True: the pages as written are read by NDLOCR-Lite and get an invisible text layer.
    sr=True: grey pages scanned below sr_below dpi are super-resolved to sr_target dpi where the glyph guard passes
    (_super_resolve). stats: a dict that receives {"sr": ...} and {"layout": ...}."""
    import tempfile
    info = page_info(src)
    bits = bilevel_pages(src)
    workers = workers or max(1, (os.cpu_count() or 2) // 2)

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
        if not layout:
            jobs = [(src, i + 1, quality, i + 1 in bits, pngs.get(i + 1)) for i in range(len(info))]
            return _make(dst, _one, jobs, info, pool, report, ocr, ocr_device)
        from .layout import SPREAD_ASPECT, plan
        # what most scans of the book are, from the page sizes alone: a book scanned page by page (most scans
        # upright) keeps a sideways scan as one page unless it shows two pages (layout.is_spread)
        wide = [((ph if rot % 180 else pw) / (pw if rot % 180 else ph)) > SPREAD_ASPECT for pw, ph, rot in info]
        prior = "spread" if sum(wide) * 2 >= len(wide) else "single"
        analyses = []
        with pool() as ex:
            for i, a in enumerate(ex.map(_analyse_one, [(src, i + 1, rot, split, prior, dewarp)
                                                        for i, (_, _, rot) in enumerate(info)])):
                analyses.append(a)
                report(i + 1, len(info), "analyse")
        # resolution as shown: the image width over the page width (turned by /Rotate)
        dpis = [a["w"] / ((ph if rot % 180 else pw) / 72) for a, (pw, ph, rot) in zip(analyses, info)]
        pages, linfo = plan(analyses, dpis, size, dpi, binding)
        if stats is not None:
            stats["layout"] = linfo
        jobs = [(src, p["scan"] + 1, info[p["scan"]][2], analyses[p["scan"]]["w"],
                 analyses[p["scan"]]["parts"][p["part"]], p, quality, p["scan"] + 1 in bits, pngs.get(p["scan"] + 1))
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
                res.append(r)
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

