# -*- coding: utf-8 -*-
"""Measure real, already-written artwork files.

This module is the "ground truth" layer of the 规范导出 skill: it opens the file
that was actually produced and reads its properties from the bytes.  Nothing
here trusts the requirement file, the figure script or the caller's hope.

Supported containers
--------------------
TIFF / TIF   Pillow (dpi from tags 282/283, compression from tag 259, colour
             space from tag 262, alpha from tag 338, ICC from tag 34675)
PDF          structural byte scan (header/EOF, MediaBox/CropBox, page count,
             /Filter, /BaseFont + /FontFile*, colour space operators, vector
             path operators) with an optional pypdf cross-check
EPS          structural byte scan (EPSF header, %%BoundingBox,
             %%HiResBoundingBox, %%DocumentNeededFonts, /FontType, colour
             operators)
PNG / JPEG   Pillow (pHYs dots-per-metre for PNG, JFIF density for JPEG)

"renderable" is reported as *structural* validity for PDF/EPS because this
runtime has no PDF renderer; the field ``renderable_basis`` says so explicitly
and the skill never claims a visual render check it did not perform.
"""
import io
import os
import re
import struct

from . import units

__all__ = ["measure_file", "ink_border_metrics", "content_bbox", "describe"]

_TIFF_COMPRESSION = {
    1: "none", 2: "ccitt-rle", 3: "ccitt-g3", 4: "ccitt-g4", 5: "lzw",
    6: "jpeg-old", 7: "jpeg", 8: "deflate", 32773: "packbits", 32946: "deflate",
}
_PDF_FILTERS = {
    "FlateDecode": "deflate", "LZWDecode": "lzw", "DCTDecode": "jpeg",
    "CCITTFaxDecode": "ccitt", "RunLengthDecode": "rle", "JPXDecode": "jpeg2000",
    "ASCII85Decode": "ascii85", "ASCIIHexDecode": "asciihex",
}


def _blank_result(path):
    return {
        "path": os.path.abspath(path),
        "name": os.path.basename(path),
        "ext": os.path.splitext(path)[1].lower(),
        "size_bytes": os.path.getsize(path) if os.path.isfile(path) else None,
        "size_kb": round(os.path.getsize(path) / 1024.0, 1) if os.path.isfile(path) else None,
        "format": "unknown",
        "magic_ok": False,
        "renderable": False,
        "renderable_basis": "file not opened",
        "width_px": None, "height_px": None,
        "dpi": None, "dpi_xy": None,
        "width_in": None, "height_in": None,
        "width_mm": None, "height_mm": None,
        "color_mode": None,
        "bits_per_channel": None,
        "compression": None,
        "has_alpha": False,
        "transparent": None,
        "fonts": [],
        "fonts_embedded": None,
        "font_types": [],
        "vector": None,
        "vector_ops": None,
        "raster_images": None,
        "page_count": None,
        "has_icc_profile": False,
        "metadata": {},
        "warnings": [],
    }


def measure_file(path):
    """Return a measurement dict for *path*; never raises for a readable file."""
    result = _blank_result(path)
    if not os.path.isfile(path):
        result["warnings"].append("file does not exist")
        return result
    with open(path, "rb") as fh:
        head = fh.read(4096)
    try:
        if head.startswith(b"%PDF") or head.startswith(b"\xef\xbb\xbf%PDF"):
            _measure_pdf(path, result)
        elif head.startswith(b"%!PS") or b"%!PS" in head[:1024]:
            _measure_eps(path, result)
        elif head[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
            _measure_tiff(path, result)
        elif head.startswith(b"\x89PNG"):
            _measure_png(path, result)
        elif head.startswith(b"\xff\xd8\xff"):
            _measure_jpeg(path, result)
        elif head[:5].lower() in (b"<?xml", b"<svg "):
            result["format"] = "SVG"
            result["magic_ok"] = True
            _measure_svg_text(result, path)
        else:
            result["warnings"].append("unrecognised magic bytes")
    except Exception as exc:                      # never let a probe kill the run
        result["warnings"].append("%s: %s" % (type(exc).__name__, exc))
    _fill_physical(result)
    return result


def describe(measurement):
    parts = [measurement.get("format") or "?"]
    if measurement.get("width_in") is not None:
        parts.append("%.2f x %.2f in" % (measurement["width_in"], measurement["height_in"]))
    if measurement.get("dpi"):
        parts.append("%g dpi" % measurement["dpi"])
    if measurement.get("color_mode"):
        parts.append(str(measurement["color_mode"]))
    if measurement.get("size_kb") is not None:
        parts.append("%.1f KB" % measurement["size_kb"])
    return " | ".join(parts)


def _fill_physical(result):
    w_px, h_px, dpi = result.get("width_px"), result.get("height_px"), result.get("dpi")
    w_in = result.get("width_in")
    h_in = result.get("height_in")
    if w_in is None and w_px and dpi:
        w_in = w_px / float(dpi)
    if h_in is None and h_px and dpi:
        h_in = h_px / float(dpi)
    result["width_in"] = units.fmt_in(w_in)
    result["height_in"] = units.fmt_in(h_in)
    result["width_mm"] = units.fmt_mm(w_in)
    result["height_mm"] = units.fmt_mm(h_in)
    if dpi:
        result["dpi"] = round(float(dpi), 4)


# ------------------------------------------------------------------- TIFF ----
def _measure_tiff(path, result):
    from PIL import Image
    with Image.open(path) as img:
        img.load()
        tags = getattr(img, "tag_v2", {}) or {}
        result["format"] = "TIFF"
        result["magic_ok"] = True
        result["width_px"], result["height_px"] = img.size
        result["color_mode"] = _pil_colour_name(img)
        dpi = None
        try:
            raw = tags.get(282), tags.get(283)
            if raw[0] and raw[1]:
                x, y = raw
                dx = float(x[0]) / float(x[1]) if isinstance(x, tuple) and len(x) == 2 else float(x)
                dy = float(y[0]) / float(y[1]) if isinstance(y, tuple) and len(y) == 2 else float(y)
                if dx > 1 and dy > 1:
                    dpi = (dx + dy) / 2.0
                    result["dpi_xy"] = [round(dx, 3), round(dy, 3)]
            elif img.info.get("dpi"):
                px, py = img.info["dpi"][:2]
                dpi = (float(px) + float(py)) / 2.0
                result["dpi_xy"] = [round(float(px), 3), round(float(py), 3)]
        except (TypeError, ValueError, ZeroDivisionError):
            result["warnings"].append("dpi tag unreadable")
        result["dpi"] = dpi
        comp = tags.get(259)
        result["compression"] = _TIFF_COMPRESSION.get(int(comp), "code:%s" % comp) if comp else "none"
        bits = tags.get(258)
        if isinstance(bits, tuple) and bits:
            result["bits_per_channel"] = int(bits[0])
        elif bits:
            try:
                result["bits_per_channel"] = int(bits)
            except (TypeError, ValueError):
                pass
        photometric = tags.get(262)
        result["metadata"]["photometric"] = photometric
        extras = tags.get(338)
        alpha = False
        if extras:
            extras_list = extras if isinstance(extras, tuple) else (extras,)
            alpha = any(int(e) in (1, 2) for e in extras_list)
        if result["color_mode"] == "RGBA":
            alpha = True
        result["has_alpha"] = bool(alpha)
        result["transparent"] = bool(alpha)
        result["has_icc_profile"] = bool(tags.get(34675) or img.info.get("icc_profile"))
        result["renderable"] = True
        result["renderable_basis"] = "decoded by Pillow (TIFF IFD parsed)"
        if comp and int(comp) not in _TIFF_COMPRESSION:
            result["warnings"].append("unusual TIFF compression code %s" % comp)


def _pil_colour_name(img):
    mode = img.mode
    if mode == "CMYK":
        return "CMYK"
    if mode in ("L", "1", "I;16", "I", "F"):
        return "GRAY"
    if mode == "LA":
        return "GRAY"
    if mode == "P":
        return "PALETTE"
    if mode in ("RGB", "RGBA"):
        return mode
    return mode


# -------------------------------------------------------------------- PDF ----
def _measure_pdf(path, result):
    with open(path, "rb") as fh:
        blob = fh.read()
    decoded = _pdf_decoded_streams(blob)
    result["format"] = "PDF"
    result["magic_ok"] = blob.startswith(b"%PDF")
    result["vector"] = True
    m = re.search(rb"%PDF-(\d+\.\d+)", blob[:1024])
    if m:
        result["metadata"]["pdf_version"] = m.group(1).decode("ascii", "ignore")
    pages = len(re.findall(rb"/Type\s*/Page[^sA-Za-z]", blob))
    count_m = re.search(rb"/Count\s+(\d+)", blob)
    if count_m:
        pages = max(pages, int(count_m.group(1)))
    result["page_count"] = pages
    box = _pdf_box(blob, b"MediaBox") or _pdf_box(blob, b"CropBox")
    if box:
        x0, y0, x1, y1 = box
        w_pt, h_pt = x1 - x0, y1 - y0
        result["width_in"] = w_pt / 72.0
        result["height_in"] = h_pt / 72.0
        result["metadata"]["mediabox_pt"] = [round(v, 3) for v in box]
        result["metadata"]["cropbox"] = bool(_pdf_box(blob, b"CropBox"))
    fonts = re.findall(rb"/BaseFont\s*/([#\w+\-.]+)", blob)
    seen = []
    for name in fonts:
        text = name.decode("latin-1")
        if text not in seen:
            seen.append(text)
    embedded_any = bool(re.search(rb"/FontFile[23]?\s", blob))
    result["fonts"] = [{"name": n, "embedded": embedded_any} for n in seen]
    result["fonts_embedded"] = embedded_any if seen else False
    # a bit more precision: one FontDescriptor without any FontFile* means fallback
    desc_count = len(re.findall(rb"/Type\s*/FontDescriptor", blob))
    embedded_count = len(re.findall(rb"/FontFile[23]?\s", blob))
    if desc_count:
        result["fonts_embedded"] = embedded_count >= desc_count
        for item in result["fonts"]:
            item["embedded"] = embedded_count >= desc_count
        result["metadata"]["font_descriptors"] = desc_count
        result["metadata"]["embedded_font_programs"] = embedded_count
    filters = sorted({_PDF_FILTERS.get(f.decode("latin-1"), f.decode("latin-1"))
                      for f in re.findall(rb"/Filter\s*/(\w+)", blob)})
    images = len(re.findall(rb"/Subtype\s*/Image", blob))
    result["compression"] = ",".join(filters) if filters else "none"
    result["raster_images"] = images
    result["vector_ops"] = len(re.findall(rb"[.\d]\s+[.\d]+\s+[mlc]\b", decoded))
    result["vector"] = result["vector_ops"] > 0
    colorspaces = []
    for token, name in ((b"/DeviceRGB", "RGB"), (b"/DeviceCMYK", "CMYK"),
                        (b"/DeviceGray", "GRAY"), (b"/ICCBased", "ICCBased")):
        if token in decoded or token in blob:
            colorspaces.append(name)
    if "CMYK" in colorspaces:
        result["color_mode"] = "CMYK"
    elif "RGB" in colorspaces or "ICCBased" in colorspaces:
        result["color_mode"] = "RGB"
    elif "GRAY" in colorspaces:
        result["color_mode"] = "GRAY"
    result["transparent"] = bool(
        re.search(rb"/SMask\b", blob)
        or re.search(rb"/ca\s+0?\.\d+", decoded)
        or re.search(rb"/CA\s+0?\.\d+", decoded))
    result["has_alpha"] = result["transparent"]
    result["metadata"]["encrypted"] = b"/Encrypt" in blob


def _pdf_decoded_streams(blob):
    """Concatenate every Flate-decoded content stream (raw bytes otherwise)."""
    import zlib
    chunks = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", blob, re.S):
        data = match.group(1)
        try:
            chunks.append(zlib.decompress(data))
        except zlib.error:
            chunks.append(data)
    return b"\n".join(chunks)
    result["renderable"] = (result["magic_ok"] and pages > 0 and box is not None
                            and blob.rstrip().endswith(b"%%EOF"))
    result["renderable_basis"] = ("structural scan (PDF header, %d page object(s), "
                                  "MediaBox, EOF marker); no PDF renderer was executed"
                                  % pages)
    try:                                          # optional independent cross-check
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(blob))
        result["metadata"]["pypdf_pages"] = len(reader.pages)
        page = reader.pages[0]
        result["metadata"]["pypdf_mediabox"] = [round(float(v), 3) for v in page.mediabox]
        if result["width_in"] is None:
            result["width_in"] = float(page.mediabox.width) / 72.0
            result["height_in"] = float(page.mediabox.height) / 72.0
    except Exception as exc:
        result["metadata"]["pypdf"] = "unavailable (%s)" % type(exc).__name__


def _pdf_box(blob, token):
    pattern = rb"/" + token + rb"\s*\[\s*(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s*\]"
    m = re.search(pattern, blob)
    if not m:
        return None
    try:
        return tuple(float(v) for v in m.groups())
    except ValueError:
        return None


# -------------------------------------------------------------------- EPS ----
def _measure_eps(path, result):
    with open(path, "rb") as fh:
        blob = fh.read()
    result["format"] = "EPS"
    result["magic_ok"] = b"%!PS" in blob[:2048]
    result["vector"] = True
    m = re.search(rb"^%%BoundingBox:\s*(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)",
                  blob, re.MULTILINE)
    hires = re.search(rb"^%%HiResBoundingBox:\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)",
                      blob, re.MULTILINE)
    if hires:
        x0, y0, x1, y1 = (float(v) for v in hires.groups())
        result["metadata"]["boundingbox"] = [round(v, 3) for v in (x0, y0, x1, y1)]
        result["metadata"]["boundingbox_source"] = "HiResBoundingBox"
    elif m:
        x0, y0, x1, y1 = (float(v) for v in m.groups())
        result["metadata"]["boundingbox"] = [x0, y0, x1, y1]
        result["metadata"]["boundingbox_source"] = "BoundingBox"
    if result["metadata"].get("boundingbox"):
        x0, y0, x1, y1 = result["metadata"]["boundingbox"]
        result["width_in"] = (x1 - x0) / 72.0
        result["height_in"] = (y1 - y0) / 72.0
    font_names = re.findall(rb"^%%DocumentNeededFonts:\s*(.+)$", blob, re.MULTILINE)
    needed = []
    for line in font_names:
        needed.extend(part.strip() for part in line.split(b",") if part.strip())
    ft = re.findall(rb"/FontType\s+(\d+)", blob)
    result["font_types"] = sorted({int(v) for v in ft})
    result["fonts"] = [{"name": n.decode("latin-1"), "embedded": None} for n in needed]
    if 42 in result["font_types"]:
        result["fonts_embedded"] = True
    elif 3 in result["font_types"]:
        result["fonts_embedded"] = None      # Type 3 = glyph procedures, not a font file
        result["metadata"]["type3_glyphs"] = len(re.findall(rb"/Subtype\s*/Type3", blob))
    else:
        result["fonts_embedded"] = None if not needed else False
    result["color_mode"] = ("CMYK" if b"setcmykcolor" in blob else
                            "RGB" if b"setrgbcolor" in blob else "GRAY")
    result["compression"] = ("ascii85" if re.search(rb"/ASCII85Decode", blob)
                             else "flate" if re.search(rb"FlateDecode", blob) else "none")
    result["transparent"] = bool(re.search(rb"/SMask|setopacity", blob))
    result["page_count"] = 1
    result["raster_images"] = len(re.findall(rb"/ImageType", blob))
    result["renderable"] = (result["magic_ok"] and bool(m or hires)
                            and (b"%%EOF" in blob or b"showpage" in blob))
    result["renderable_basis"] = ("structural scan (EPSF header, BoundingBox, "
                                  "showpage/%%EOF); no PostScript interpreter was executed")


# ------------------------------------------------------------- PNG / JPEG ----
def _measure_png(path, result):
    from PIL import Image
    with Image.open(path) as img:
        img.load()
        result["format"] = "PNG"
        result["magic_ok"] = True
        result["width_px"], result["height_px"] = img.size
        result["color_mode"] = _pil_colour_name(img)
        result["compression"] = "deflate (PNG IDAT)"
        dpi = None
        if img.info.get("dpi"):
            dpi = float(img.info["dpi"][0])
            result["dpi_xy"] = [round(float(v), 3) for v in img.info["dpi"][:2]]
        result["dpi"] = dpi
        result["has_alpha"] = "A" in img.mode or "transparency" in img.info
        result["transparent"] = bool(result["has_alpha"])
        result["has_icc_profile"] = bool(img.info.get("icc_profile"))
        result["renderable"] = True
        result["renderable_basis"] = "decoded by Pillow"


def _measure_jpeg(path, result):
    from PIL import Image
    with Image.open(path) as img:
        img.load()
        result["format"] = "JPEG"
        result["magic_ok"] = True
        result["width_px"], result["height_px"] = img.size
        result["color_mode"] = _pil_colour_name(img)
        result["compression"] = "jpeg"
        dpi = None
        if img.info.get("dpi"):
            dpi = float(img.info["dpi"][0])
        result["dpi"] = dpi
        result["has_icc_profile"] = bool(img.info.get("icc_profile"))
        result["renderable"] = True
        result["renderable_basis"] = "decoded by Pillow"


def _measure_svg_text(result, path):
    from .caseio import load_text
    text = load_text(path)
    m = re.search(r'viewBox\s*=\s*"([\d.\-+ ]+)"', text)
    if m:
        parts = [float(v) for v in m.group(1).split()]
        if len(parts) == 4:
            result["metadata"]["viewbox"] = parts
    result["metadata"]["text_elements"] = len(re.findall(r"<text\b", text))
    result["vector"] = True
    result["compression"] = "none"
    result["renderable"] = "<svg" in text
    result["renderable_basis"] = "SVG well-formedness scan (no renderer executed)"


# ------------------------------------------------------------ raster stats ---
def ink_border_metrics(image, tol=12, band=None):
    """Fraction of border pixel columns/rows that carry ink (non-background).

    A high value (default threshold 0.02 of the border band) means content runs
    into the physical edge: the classic symptom of a clipped export.
    """
    img = image.convert("RGB")
    w, h = img.size
    band = band or max(1, int(round(min(w, h) * 0.004)))
    pixels = img.load()
    corner = pixels[0, 0]
    ink = {"left": 0, "right": 0, "top": 0, "bottom": 0}
    counts = {"left": 0, "right": 0, "top": 0, "bottom": 0}
    for x in range(w):
        for y in range(band):
            for side, yy in (("top", y), ("bottom", h - 1 - y)):
                counts[side] += 1
                if _diff(pixels[x, yy], corner) > tol:
                    ink[side] += 1
    for y in range(h):
        for x in range(band):
            for side, xx in (("left", x), ("right", w - 1 - x)):
                counts[side] += 1
                if _diff(pixels[xx, y], corner) > tol:
                    ink[side] += 1
    return {
        "band_px": band,
        "left": round(ink["left"] / max(1, counts["left"]), 4),
        "right": round(ink["right"] / max(1, counts["right"]), 4),
        "top": round(ink["top"] / max(1, counts["top"]), 4),
        "bottom": round(ink["bottom"] / max(1, counts["bottom"]), 4),
        "touches_edge": any(ink[k] / max(1, counts[k]) > 0.02 for k in ink),
        "threshold": 0.02,
    }


def content_bbox(image, tol=12):
    """Bounding box of non-background content, in pixels, plus free margins."""
    img = image.convert("RGB")
    w, h = img.size
    bg = img.getpixel((0, 0))
    px = img.load()
    left, top, right, bottom = w, h, -1, -1
    for y in range(h):
        row_has = False
        for x in range(w):
            if _diff(px[x, y], bg) > tol:
                if x < left:
                    left = x
                if x > right:
                    right = x
                row_has = True
                if y < top:
                    top = y
        if row_has and y > bottom:
            bottom = y
    if right < 0:
        return {"bbox": None, "empty": True, "margins_px": None, "margins_in": None}
    return {
        "bbox": [left, top, right + 1, bottom + 1],
        "empty": False,
        "margins_px": {"left": left, "top": top, "right": w - right - 1,
                       "bottom": h - bottom - 1},
        "size_px": [w, h],
    }


def _diff(a, b, tol=0):
    return (abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])) > tol
