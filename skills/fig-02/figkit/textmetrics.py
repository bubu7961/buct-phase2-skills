# -*- coding: utf-8 -*-
"""Font metrics, wrapping and box fitting without any GUI toolkit.

The 文字修正 skill has to *decide* where to break a bilingual label and which
font size still fits, before an image is generated.  Guessing from character
counts is unreliable (CJK glyphs are ~1 em wide, Latin lowercase ~0.5 em, and a
single "µ" changes the width of a whole token), so this module measures text
with Pillow when a font file is available and falls back to a documented
per-character width table otherwise.

The table model is intentionally conservative (it errs on the wide side), so a
plan that fits the table also fits the real font in almost all cases.
"""
import os
import re
import sys

__all__ = [
    "find_font", "measure", "wrap_text", "fit_size", "lines_bbox",
    "is_cjk", "tokenise", "table_width",
]

_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyh.ttf",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
]

# wide/narrow classes for the table fallback, in em
_CJK_RE = re.compile(
    "[\u1100-\u11ff\u2e80-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff"
    "\ua960-\ua97f\uac00-\ud7af\uf900-\ufaff\ufe30-\ufe4f\uff00-\uffef]")
_WIDE_PUNCT = set("，。、；：？！（）【】《》“”‘’—…％℃±×·")
_NARROW = set("iljfcrtI.,;:'!|`()[]{}")


def is_cjk(char):
    return bool(_CJK_RE.match(char))


def find_font(preferred=None):
    """Return a usable font path or ``None`` (table fallback is then used)."""
    for path in ([preferred] if preferred else []) + _FONT_CANDIDATES:
        if path and os.path.isfile(path):
            return path
    try:                                   # matplotlib ships DejaVuSans
        import matplotlib
        cand = os.path.join(matplotlib.get_data_path(), "fonts", "ttf", "DejaVuSans.ttf")
        if os.path.isfile(cand):
            return cand
    except Exception:
        pass
    return None


def table_width(text, size_px):
    """Conservative width estimate in pixels for a string at *size_px*."""
    total = 0.0
    for ch in text:
        if is_cjk(ch) or ch in _WIDE_PUNCT:
            total += 1.0
        elif ch in _NARROW:
            total += 0.33
        elif ch == " ":
            total += 0.30
        elif ch.isupper():
            total += 0.66
        else:
            total += 0.55
    return total * size_px


_cache = {}


def measure(text, size_px, font_path=None):
    """Width of *text* in pixels (font metrics when available, else table)."""
    if size_px <= 0:
        return 0.0
    path = font_path or find_font()
    if not path:
        return table_width(text, size_px)
    key = (path, size_px)
    font = _cache.get(key)
    if font is None:
        try:
            from PIL import ImageFont
            font = ImageFont.truetype(path, int(round(size_px)), index=0)
        except Exception:
            return table_width(text, size_px)
        _cache[key] = font
    try:
        return float(font.getlength(text))
    except Exception:
        try:
            box = font.getbbox(text)
            return float(box[2] - box[0])
        except Exception:
            return table_width(text, size_px)


_TOKEN_RE = re.compile(
    r"([A-Za-z0-9]+(?:[.,][A-Za-z0-9]+)*)|(\s+)|(.)", re.S)


def tokenise(text, break_anywhere=False):
    """Split into layout tokens: words, spaces, (optionally) single characters."""
    tokens = []
    for word, space, other in _TOKEN_RE.findall(text):
        if space:
            tokens.append(("space", space))
        elif word:
            tokens.append(("word", word))
        elif other:
            if break_anywhere or is_cjk(other) or other in _WIDE_PUNCT:
                tokens.append(("char", other))
            else:
                tokens.append(("word", other))
    return tokens


def _no_break_before(char):
    return char in "，。、；：？！）》】”’%‰℃°±×·…,.;:?!)]}>"


def _no_break_after(char):
    return char in "（《【“‘([{<"


def _units(text, break_anywhere=False, protect=None):
    """Split text into unbreakable layout units (word / CJK char / glyph).

    A space becomes an attribute of the *following* unit instead of a unit of
    its own, so trailing spaces never reach the end of a line.  Phrases listed
    in *protect* (e.g. ``"百分比"``, ``"µm"``, ``"Na+/K+-ATPase"``) survive as one
    unit and are never split across lines.
    """
    units = []
    pending_space = False
    protect = [p for p in (protect or []) if p]
    if protect:
        pattern = "(" + "|".join(re.escape(p) for p in
                                 sorted(set(protect), key=len, reverse=True)) + ")"
        chunks = re.split(pattern, text)
        keep = set(protect)
    else:
        chunks, keep = [text], set()
    for chunk in chunks:
        if not chunk:
            continue
        if chunk in keep:
            units.append({"text": chunk, "space": pending_space})
            pending_space = False
            continue
        for word, space, other in _TOKEN_RE.findall(chunk):
            if space:
                pending_space = True
                continue
            token = word or other
            if not token:
                continue
            if break_anywhere or is_cjk(token) or len(token) == 1:
                for ch in token:
                    units.append({"text": ch, "space": pending_space})
                    pending_space = False
            else:
                units.append({"text": token, "space": pending_space})
                pending_space = False
    return units


def wrap_text(text, max_width_px, size_px, max_lines=None, font_path=None,
              break_anywhere=False, protect=None):
    """Greedy wrap that respects CJK break rules and never splits a unit.

    Break rules (all machine-checkable):

    * a line never starts with closing punctuation;
    * a line never ends with an opening bracket;
    * ``µ`` / ``°C`` / ``%`` stay attached to their number because the tokeniser
      never splits inside a word;
    * an unbreakable unit wider than the box yields ``fits=False`` instead of
      being silently cut.

    Returns ``(lines, fits)``.
    """
    text = re.sub(r"[ \t\u00a0]+", " ", str(text)).strip()
    if not text:
        return [""], True

    def width(s):
        return measure(s, size_px, font_path)

    units = _units(text, break_anywhere=break_anywhere, protect=protect)
    oversized = any(width(u["text"]) > max_width_px + 0.5 for u in units)
    lines, current = [], ""
    for unit in units:
        token = unit["text"]
        joiner = " " if (unit["space"] and current and not is_cjk(token)
                         and not is_cjk(current[-1])) else ""
        trial = current + joiner + token
        if not current or width(trial) <= max_width_px + 0.5:
            current = trial
            continue
        if _no_break_before(token) or _no_break_after(current[-1]):
            current = trial                      # keep punctuation with its word
            continue
        lines.append(current.rstrip())
        current = token
    if current.strip():
        lines.append(current.rstrip())
    if not lines:
        lines = [""]
    fits = not oversized and (max_lines is None or len(lines) <= max_lines)
    return lines, fits


def fit_size(text, box_w_px, box_h_px, max_lines, size_candidates,
             line_height=1.28, font_path=None, protect=None):
    """Largest candidate size whose wrapped block fits the box.

    Returns ``{"size_px":..., "lines": [...], "fits": bool, "width_px":...,
    "height_px":...}``; when nothing fits, the smallest candidate is returned
    with ``fits: False`` and the caller must escalate (shorter wording or a
    larger box) instead of silently overflowing.
    """
    candidates = sorted([c for c in size_candidates if c > 0], reverse=True)
    if not candidates:
        candidates = [10]
    chosen = None
    for size in candidates:
        lines, ok = wrap_text(text, box_w_px, size, max_lines=max_lines,
                              font_path=font_path, protect=protect)
        width = max(measure(line, size, font_path) for line in lines) if lines else 0
        height = size * line_height * len(lines)
        if ok and width <= box_w_px + 0.5 and height <= box_h_px + 0.5:
            chosen = {"size_px": size, "lines": lines, "fits": True,
                      "width_px": round(width, 2), "height_px": round(height, 2)}
            break
    if chosen is None:
        size = candidates[-1]
        lines, _ = wrap_text(text, box_w_px, size, max_lines=max_lines,
                             font_path=font_path, protect=protect)
        width = max(measure(line, size, font_path) for line in lines) if lines else 0
        chosen = {"size_px": size, "lines": lines, "fits": False,
                  "width_px": round(width, 2), "height_px": round(size * line_height * len(lines), 2)}
    chosen["max_lines"] = max_lines
    return chosen


def lines_bbox(lines, size_px, x, y, anchor="start", line_height=1.28,
               align="start"):
    """Axis-aligned boxes for each rendered line (y is the first baseline)."""
    boxes = []
    for index, line in enumerate(lines):
        width = measure(line, size_px)
        if anchor == "middle" or align == "center":
            left = x - width / 2.0
        elif anchor == "end" or align == "right":
            left = x - width
        else:
            left = x
        baseline = y + index * size_px * line_height
        boxes.append({
            "line": line,
            "x": round(left, 2),
            "y": round(baseline - size_px * 0.88, 2),
            "w": round(width, 2),
            "h": round(size_px * 1.16, 2),
            "baseline": round(baseline, 2),
        })
    return boxes
