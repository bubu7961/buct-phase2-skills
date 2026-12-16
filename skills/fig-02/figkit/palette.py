# -*- coding: utf-8 -*-
"""Colour maths + palette extraction, used to prove that a *series* of figures
really shares one palette instead of merely claiming to.

* sRGB <-> CIELAB (D65, sRGB primaries) with a CIE76 colour difference.
  CIEDE2000 would be marginally better but adds ~80 lines and a numeric risk for
  no practical gain at the "did the palette drift" resolution we need.
* WCAG 2.x relative luminance + contrast ratio, for the accessibility rule
  "label ink on the locked background must reach 4.5:1".
* Palette extraction from a real PNG/TIFF/JPEG via Pillow colour quantisation;
  the returned swatches are what the figures actually contain, not what the
  config asked for.

Everything works on plain tuples/lists too, so tests need no imaging library.
"""
import colorsys

__all__ = [
    "parse_color", "to_hex", "relative_luminance", "contrast_ratio",
    "srgb_to_lab", "delta_e76", "nearest_palette_entry", "quantise_palette",
    "palette_from_image", "parse_palette", "rgb_to_hsv", "hue_distance",
    "analyse_palette",
]

_NAMED = {
    "white": (255, 255, 255), "black": (0, 0, 0), "red": (255, 0, 0),
    "green": (0, 128, 0), "blue": (0, 0, 255), "gray": (128, 128, 128),
    "grey": (128, 128, 128), "orange": (255, 165, 0), "purple": (128, 0, 128),
    "navy": (0, 0, 128), "teal": (0, 128, 128), "brown": (165, 42, 42),
    "gold": (255, 215, 0),
}


def parse_color(value, default=None):
    """Parse ``#2F5D8C`` / ``2F5D8C`` / ``rgb(47,93,140)`` / ``(47, 93, 140)``."""
    if value is None:
        return default
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        try:
            return tuple(max(0, min(255, int(round(float(c))))) for c in value[:3])
        except (TypeError, ValueError):
            return default
    if isinstance(value, int):
        return ((value >> 16) & 255, (value >> 8) & 255, value & 255)
    text = str(value).strip().lower()
    if not text:
        return default
    if text in _NAMED:
        return _NAMED[text]
    if text.startswith("rgb"):
        nums = [float(x) for x in __import__("re").findall(r"[\d.]+", text)]
        if len(nums) >= 3:
            return tuple(max(0, min(255, int(round(c)))) for c in nums[:3])
        return default
    hexpart = text.lstrip("#")
    if len(hexpart) == 3:
        hexpart = "".join(c * 2 for c in hexpart)
    if len(hexpart) == 8:          # RRGGBBAA -> drop alpha
        hexpart = hexpart[:6]
    if len(hexpart) != 6:
        return default
    try:
        return (int(hexpart[0:2], 16), int(hexpart[2:4], 16), int(hexpart[4:6], 16))
    except ValueError:
        return default


def to_hex(rgb):
    if rgb is None:
        return None
    return "#%02X%02X%02X" % tuple(int(round(c)) for c in rgb[:3])


def _srgb_channel(c):
    c = c / 255.0
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def relative_luminance(rgb):
    r, g, b = (_srgb_channel(c) for c in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(rgb_a, rgb_b):
    la, lb = relative_luminance(rgb_a), relative_luminance(rgb_b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


_WHITE_XYZ = (0.95047, 1.00000, 1.08883)


def srgb_to_lab(rgb):
    r, g, b = (_srgb_channel(c) for c in rgb[:3])
    x = 0.4124564 * r + 0.3575761 * g + 0.1804375 * b
    y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    z = 0.0193339 * r + 0.1191920 * g + 0.9503041 * b

    def f(t):
        return t ** (1.0 / 3.0) if t > 0.008856 else (7.787 * t + 16.0 / 116.0)

    fx, fy, fz = f(x / _WHITE_XYZ[0]), f(y / _WHITE_XYZ[1]), f(z / _WHITE_XYZ[2])
    return (116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz))


def delta_e76(rgb_a, rgb_b):
    """CIE76 colour difference (1 unit ~ just-noticeable in a flat patch)."""
    if rgb_a is None or rgb_b is None:
        return None
    la, aa, ba = srgb_to_lab(rgb_a)
    lb, ab, bb = srgb_to_lab(rgb_b)
    return ((la - lb) ** 2 + (aa - ab) ** 2 + (ba - bb) ** 2) ** 0.5


def nearest_palette_entry(rgb, palette):
    """Return ``(index, entry, delta_e)`` for the closest palette colour."""
    if not palette:
        return None, None, None
    best = (None, None, None)
    for idx, entry in enumerate(palette):
        d = delta_e76(rgb, entry)
        if d is None:
            continue
        if best[2] is None or d < best[2]:
            best = (idx, entry, d)
    return best


def parse_palette(values):
    """Normalise a palette declaration (list, dict or comma string) to rgb tuples."""
    if values is None:
        return []
    if isinstance(values, str):
        parts = [p.strip() for p in values.replace(";", ",").split(",") if p.strip()]
    elif isinstance(values, dict):
        ordered = sorted(values.items(), key=lambda kv: str(kv[0]))
        parts = [v for _, v in ordered]
    else:
        parts = list(values)
    out = []
    for item in parts:
        if isinstance(item, dict):
            for key in ("hex", "color", "colour", "value", "rgb", "hex_code"):
                if key in item:
                    item = item[key]
                    break
        rgb = parse_color(item)
        if rgb is not None:
            out.append(rgb)
    return out


def quantise_palette(image, n=8, max_side=256):
    """Quantise a Pillow image to at most *n* swatches, most frequent first.

    The image is downscaled first: palette identity does not change but
    quantisation becomes fast and stable for 300 dpi output.
    """
    img = image
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    w, h = img.size
    if max(w, h) > max_side:
        scale = max_side / float(max(w, h))
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))))
    if hasattr(img, "quantize"):
        try:
            q = img.convert("RGB").quantize(colors=n, method=0)
        except Exception:
            q = img.convert("RGB").quantize(colors=n)
        raw = q.getpalette() or []
        counts = sorted(q.getcolors() or [], reverse=True)
        out = []
        for count, index in counts[:n]:
            rgb = tuple(raw[index * 3:index * 3 + 3])
            if len(rgb) == 3:
                out.append({"rgb": rgb, "hex": to_hex(rgb), "share": None,
                            "pixels": count})
        total = float(sum(c for c, _ in counts[:n])) or 1.0
        for item in out:
            item["share"] = round(item["pixels"] / total, 4)
        return out
    # exotic fallback: 4-bit histogram
    hist = {}
    for count, rgb in image.convert("RGB").getcolors(maxcolors=1 << 20) or []:
        key = tuple((c // 16) * 16 for c in rgb)
        hist[key] = hist.get(key, 0) + count
    ordered = sorted(hist.items(), key=lambda kv: -kv[1])[:n]
    total = float(sum(c for _, c in ordered)) or 1.0
    return [{"rgb": k, "hex": to_hex(k), "share": round(c / total, 4), "pixels": c}
            for k, c in ordered]


def palette_from_image(path, n=8):
    """Extract the dominant colours of an image file (requires Pillow)."""
    from PIL import Image
    with Image.open(path) as img:
        img.load()
        return quantise_palette(img, n=n)


def hsv_sort_key(rgb):
    h, s, v = colorsys.rgb_to_hsv(*[c / 255.0 for c in rgb[:3]])
    return (round(h, 2), -v)


# ------------------------------------------------------- per-pixel analysis --
def rgb_to_hsv(rgb):
    """Hue in degrees [0,360), saturation and value in [0,1]."""
    h, s, v = colorsys.rgb_to_hsv(*[max(0, min(255, c)) / 255.0 for c in rgb[:3]])
    return h * 360.0, s, v


def hue_distance(h1, h2):
    """Shortest angular distance between two hues, in degrees."""
    d = abs((h1 - h2) % 360.0)
    return min(d, 360.0 - d)


def _is_achromatic(rgb, sat_floor):
    _h, s, _v = rgb_to_hsv(rgb)
    return s < sat_floor


def analyse_palette(image, allowed, background, hue_tol=15.0, sat_floor=0.12,
                    bg_delta=8.0, gray_delta=16.0, max_side=448):
    """Classify every (downscaled) pixel against the allowed palette.

    A pixel is *background* when it sits within ``bg_delta`` of the background
    colour, and is excluded from the denominator.  Otherwise it matches when

    * it is achromatic (saturation < ``sat_floor``) -- greys are the neutral
      axis of any figure (ink, grid, antialiased edges) and cannot violate a
      palette lock, or
    * its hue is within ``hue_tol`` degrees of a saturated palette entry.

    Hue-family matching is what makes the metric robust against antialiasing:
    a half-transparent edge pixel of ``#2F5D8C`` is still a blue pixel, whereas
    a colour that is simply *not in the palette* (magenta on a blue series)
    cannot match any hue family.

    Returns a dict with ``coverage`` (share of non-background pixels that match),
    ``off_palette_mass`` (share of saturated pixels matching no hue), and the
    measured colour families, so a report can show what was actually found.
    """
    img = image.convert("RGB")
    w, h = img.size
    if max(w, h) > max_side:
        scale = max_side / float(max(w, h))
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))))
    pixels = list(img.getdata())

    allowed = [c for c in allowed if c is not None]
    saturated = [c for c in allowed if not _is_achromatic(c, sat_floor)]
    sat_hues = [(c, rgb_to_hsv(c)[0]) for c in saturated]
    total = matched = sat_total = sat_off = neutral = 0
    families = {}
    off_samples = {}
    for rgb in pixels:
        rgb = tuple(rgb[:3])
        if delta_e76(rgb, background) <= bg_delta:
            continue
        total += 1
        hue, sat, _value = rgb_to_hsv(rgb)
        if sat < sat_floor:
            matched += 1
            neutral += 1
            continue
        sat_total += 1
        best = None
        for colour, palette_hue in sat_hues:
            distance = hue_distance(hue, palette_hue)
            if best is None or distance < best[0]:
                best = (distance, colour)
        if best and best[0] <= hue_tol:
            matched += 1
            key = to_hex(best[1])
            families[key] = families.get(key, 0) + 1
        else:
            sat_off += 1
            key = to_hex(tuple(c // 16 * 16 for c in rgb))
            off_samples[key] = off_samples.get(key, 0) + 1
    return {
        "coverage": round(matched / total, 4) if total else 1.0,
        "off_palette_mass": round(sat_off / sat_total, 4) if sat_total else 0.0,
        "neutral_mass": round(neutral / total, 4) if total else 0.0,
        "saturated_mass": round(sat_total / total, 4) if total else 0.0,
        "pixels_considered": total,
        "hue_families": {k: round(v / max(1, sat_total), 4)
                         for k, v in sorted(families.items(), key=lambda kv: -kv[1])},
        "off_palette_samples": [{"hex": k, "share": round(v / max(1, sat_total), 4)}
                                for k, v in sorted(off_samples.items(),
                                                   key=lambda kv: -kv[1])[:5]],
        "hue_tolerance_deg": hue_tol,
        "saturation_floor": sat_floor,
    }
