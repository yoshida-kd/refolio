"""An invisible text layer for book.write_pdf: OCR lines drawn in text render mode 3 over the page image.

Nothing visible changes: the text has no glyphs (a tiny TrueType font with two empty glyphs, every CID -> glyph 1)
and is drawn invisibly. Search and copy work through the ToUnicode map (CID -> the line's characters, including
those outside the BMP). Horizontal lines are stretched to their box with Tz; vertical lines use Identity-V and are
spaced to their box with Tc. A line's box is in pixels of the page image, which fills the page.
"""
import struct
import zlib


def glyphless_font():
    """A valid TrueType font with 2 glyphs (.notdef and one empty glyph), advance 1000/1000 em."""
    def u16(*v):
        return struct.pack(">" + "H" * len(v), *v)

    def i16(*v):
        return struct.pack(">" + "h" * len(v), *v)
    when = 3850070400                                       # 2026-01-01, seconds since 1904 (fixed: same bytes every run)
    head = (struct.pack(">IIIIHH", 0x00010000, 0x00010000, 0, 0x5F0F3CF5, 0x000B, 1000) + struct.pack(">qq", when, when)
            + i16(0, 0, 1000, 1000) + u16(0, 3) + i16(2, 0, 0))
    hhea = struct.pack(">I", 0x00010000) + i16(1000, 0, 0) + u16(1000) + i16(0, 0, 1000, 1, 0, 0, 0, 0, 0, 0, 0) + u16(2)
    maxp = struct.pack(">I", 0x00010000) + u16(2, 4, 1, 0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0)
    hmtx = u16(1000) + i16(0) + u16(1000) + i16(0)
    # glyph 1 is a 1000 x 1000 square: never painted (text render mode 3), but PDFium needs a glyph box to keep the
    # character of a rotated or vertical line (with empty glyphs it dropped them all, 2026-11-27)
    glyf = (i16(1, 0, 0, 1000, 1000) + u16(3, 0) + b"\x01" * 4
            + i16(0, 1000, 0, -1000) + i16(0, 0, 1000, 0))
    loca = u16(0, 0, len(glyf) // 2)
    sub = u16(4, 24, 0, 2, 2, 0, 0, 0xFFFF, 0, 0xFFFF) + i16(1) + u16(0)   # format 4, one terminating segment
    cmap = u16(0, 1, 3, 1) + struct.pack(">I", 12) + sub
    names = [(1, "RefolioGlyphless"), (2, "Regular"), (4, "RefolioGlyphless"), (6, "RefolioGlyphless")]
    strings, recs, off = b"", b"", 0
    for nid, s in names:
        b = s.encode("utf-16-be")
        recs += u16(3, 1, 0x409, nid, len(b), off)
        strings += b
        off += len(b)
    name = u16(0, len(names), 6 + 12 * len(names)) + recs + strings
    os2 = (u16(1) + i16(1000) + u16(400, 5, 0) + i16(500, 500, 0, 0, 500, 500, 0, 0, 50, 250, 0) + b"\0" * 10
           + b"\0" * 16 + b"RFLO" + u16(0x40, 0x20, 0xFFFF) + i16(1000, 0, 0) + u16(1000, 0) + b"\0" * 8)
    post = struct.pack(">II", 0x00030000, 0) + i16(-100, 50) + b"\0" * 20
    tables = dict(cmap=cmap, glyf=glyf, head=head, hhea=hhea, hmtx=hmtx, loca=loca, maxp=maxp, name=name,
                  post=post, **{"OS/2": os2})

    def checksum(b):
        b += b"\0" * (-len(b) % 4)
        return sum(struct.unpack(">%dI" % (len(b) // 4), b)) & 0xFFFFFFFF
    tags = sorted(tables)
    n = len(tags)
    es = n.bit_length() - 1
    out = struct.pack(">IHHHH", 0x00010000, n, 16 << es, es, n * 16 - (16 << es))
    off = 12 + 16 * n
    body = b""
    for tag in tags:
        t = tables[tag]
        out += tag.encode().ljust(4) + struct.pack(">III", checksum(t), off + len(body), len(t))
        body += t + b"\0" * (-len(t) % 4)
    font = bytearray(out + body)
    adj = (0xB1B0AFBA - checksum(bytes(font))) & 0xFFFFFFFF
    i = 12 + 16 * tags.index("head") + 8
    hoff = struct.unpack(">I", font[i:i + 4])[0]
    font[hoff + 8:hoff + 12] = struct.pack(">I", adj)
    return bytes(font)


class Layer:
    """Collects the characters of the whole document (each distinct character gets a CID) and writes the page
    operators. Call page_ops() for each page, then objects() once at the end."""

    def __init__(self):
        self.cid = {}

    def _hex(self, text):
        out = []
        for ch in text:
            c = self.cid.get(ch)
            if c is None:
                c = self.cid[ch] = len(self.cid) + 1
            out.append(f"{c:04X}")
        return "".join(out)

    def page_ops(self, lines, img_w, img_h, pw, ph, h_font="/FH", v_font="/FV"):
        """lines: [dict(box=(x0, y0, x1, y1) in image px, text=str, vertical=bool)]. Returns PDF operators."""
        sx, sy = pw / img_w, ph / img_h
        ops = ["BT", "3 Tr"]
        for ln in lines:
            text = "".join(ch for ch in ln["text"] if ch.isprintable() and not ch.isspace())
            if not text:
                continue
            x0, y0, x1, y1 = ln["box"]
            w, h = (x1 - x0) * sx, (y1 - y0) * sy
            if w <= 0 or h <= 0:
                continue
            n = len(text)
            if ln.get("vertical"):
                size = w
                tc = (n * size - h) / n                       # vertical advance is -size + Tc
                top = ph - y0 * sy
                ops.append(f"{v_font} {size:.2f} Tf 100 Tz {tc:.3f} Tc 1 0 0 1 {(x0 * sx + w / 2):.2f} "
                           f"{(top - .12 * size):.2f} Tm <{self._hex(text)}> Tj")
            else:
                size = h
                tz = 100 * w / (n * size)
                ops.append(f"{h_font} {size:.2f} Tf {tz:.2f} Tz 0 Tc 1 0 0 1 {(x0 * sx):.2f} {(ph - y1 * sy):.2f} Tm "
                           f"<{self._hex(text)}> Tj")
        ops.append("ET")
        return "\n".join(ops)

    def to_unicode(self):
        items = sorted(self.cid.items(), key=lambda kv: kv[1])
        body = []
        for i in range(0, len(items), 100):
            chunk = items[i:i + 100]
            body.append(f"{len(chunk)} beginbfchar")
            body += [f"<{c:04X}> <{ch.encode('utf-16-be').hex().upper()}>" for ch, c in chunk]
            body.append("endbfchar")
        return ("/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
                "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
                "/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
                "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
                + "\n".join(body) + "\nendcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n").encode()

    def cid_to_gid(self):
        """Every CID used -> glyph 1 (CID 0 -> .notdef)."""
        return b"\0\0" + b"\0\1" * len(self.cid)

    def objects(self, ids):
        """The font objects as {id: body}. ids: dict with keys fh, fv, cid, desc, file, tounicode, gidmap."""
        font = zlib.compress(glyphless_font(), 9)
        tu = zlib.compress(self.to_unicode(), 9)
        gm = zlib.compress(self.cid_to_gid(), 9)

        def stream(data, extra=""):
            return f"<< /Length {len(data)} /Filter /FlateDecode{extra} >>\nstream\n".encode() + data + b"\nendstream"
        base = "/RefolioGlyphless"
        return {
            ids["fh"]: (f"<< /Type /Font /Subtype /Type0 /BaseFont {base} /Encoding /Identity-H "
                        f"/DescendantFonts [{ids['cid']} 0 R] /ToUnicode {ids['tounicode']} 0 R >>").encode(),
            ids["fv"]: (f"<< /Type /Font /Subtype /Type0 /BaseFont {base} /Encoding /Identity-V "
                        f"/DescendantFonts [{ids['cid']} 0 R] /ToUnicode {ids['tounicode']} 0 R >>").encode(),
            ids["cid"]: (f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont {base} "
                         f"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
                         f"/FontDescriptor {ids['desc']} 0 R /DW 1000 /DW2 [880 -1000] "
                         f"/CIDToGIDMap {ids['gidmap']} 0 R >>").encode(),
            ids["desc"]: (f"<< /Type /FontDescriptor /FontName {base} /Flags 4 /FontBBox [0 0 1000 1000] "
                          f"/ItalicAngle 0 /Ascent 1000 /Descent 0 /CapHeight 1000 /StemV 80 "
                          f"/FontFile2 {ids['file']} 0 R >>").encode(),
            ids["file"]: stream(font, f" /Length1 {len(glyphless_font())}"),
            ids["tounicode"]: stream(tu),
            ids["gidmap"]: stream(gm),
        }
