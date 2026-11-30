"""Reading scanned PDFs with pypdfium2 (a wheel on every OS: no poppler to install).

A scan page normally holds one image. It is taken as stored: a JPEG (DCTDecode) is decoded from its own bytes, so
nothing is re-rendered or resampled (the same pixels as `pdfimages -j`). Other pages are rendered at `dpi`.
"""
import cv2
import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as raw


def open_pdf(path):
    return pdfium.PdfDocument(path)


def page_count(path):
    doc = open_pdf(path)
    try:
        return len(doc)
    finally:
        doc.close()


def page_info(path):
    """[(width_pt, height_pt, rotate)] for every page. The size is before /Rotate (the crop box, as pdfinfo prints
    it); get_size() would give it after the rotation, and write_pdf takes the unrotated size plus /Rotate."""
    doc = open_pdf(path)
    try:
        out = []
        for i in range(len(doc)):
            p = doc[i]
            x0, y0, x1, y1 = p.get_cropbox()
            out.append((float(x1 - x0), float(y1 - y0), int(p.get_rotation())))
        return out
    finally:
        doc.close()


def _images(page):
    return list(page.get_objects(filter=(raw.FPDF_PAGEOBJ_IMAGE,), max_depth=2))


def image_info(path):
    """[(n_images, bits_per_pixel of the only image or None, (width_px, height_px) or None)] per page."""
    doc = open_pdf(path)
    try:
        out = []
        for i in range(len(doc)):
            ims = _images(doc[i])
            if len(ims) == 1:
                m = ims[0].get_metadata()
                out.append((1, int(m.bits_per_pixel), (int(m.width), int(m.height))))
            else:
                out.append((len(ims), None, None))
        return out
    finally:
        doc.close()


def bilevel_pages(path):
    """1-based numbers of pages whose only image is 1 bit (a black-and-white scan, e.g. CCITT)."""
    return {i + 1 for i, (n, bpp, _) in enumerate(image_info(path)) if n == 1 and bpp == 1}


def _decode(img, color):
    """One image object as stored. JPEG bytes are decoded directly; other filters go through PDFium's bitmap of the
    image at its own size (no page transform)."""
    flag = cv2.IMREAD_COLOR if color else cv2.IMREAD_GRAYSCALE
    if img.get_filters(skip_simple=True) == ["DCTDecode"]:
        a = cv2.imdecode(np.frombuffer(bytes(img.get_data(decode_simple=True)), np.uint8), flag)
        if a is not None:
            return a
    a = img.get_bitmap(render=False).to_numpy()
    if a.ndim == 2:
        return cv2.cvtColor(a, cv2.COLOR_GRAY2BGR) if color else a
    if a.shape[2] == 4:
        a = a[..., :3]
    return a if color else cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)


def page_image(path, page, dpi=300, color=True, strict=False):
    """The scan of one page (1-based) as stored. A page made of several images (or none) is rendered at `dpi`,
    unless strict, which raises instead (callers that need the stored pixels)."""
    doc = open_pdf(path)
    try:
        p = doc[page - 1]
        ims = _images(p)
        if len(ims) == 1:
            return _decode(ims[0], color)
        if strict:
            raise RuntimeError(f"{path} p.{page}: {len(ims)} images")
        bm = p.render(scale=dpi / 72, grayscale=not color)
        a = bm.to_numpy()
        if a.ndim == 3 and a.shape[2] == 4:
            a = a[..., :3]
        if not color and a.ndim == 3:
            a = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)
        return a
    finally:
        doc.close()
