# -*- coding: utf-8 -*-
"""Length / resolution arithmetic for print-bound scientific artwork.

Everything canonical in figkit is expressed in **inches** (the unit matplotlib's
``figsize`` and ``savefig(dpi=...)`` use) plus **dots per inch**.  This module is
the single place where mm / cm / pt / px are converted, so a case that says
``"width": "174 mm"`` and a case that says ``"width_in": 6.8504`` behave
identically.

Rounding policy: conversions keep full float precision; only the *reporting*
helpers round (lengths to 3 decimals in inches, 2 in mm; dpi to 3).
"""
import re

__all__ = [
    "MM_PER_IN", "PT_PER_IN", "LENGTH_UNITS", "to_inches", "to_mm", "to_points",
    "from_inches", "parse_length", "parse_dpi", "px_from_inches",
    "inches_from_px", "fmt_in", "fmt_mm", "same_length",
]

MM_PER_IN = 25.4
PT_PER_IN = 72.0

# canonical unit name -> factor to inches
LENGTH_UNITS = {
    "in": 1.0, "inch": 1.0, "inches": 1.0, '"': 1.0, "英寸": 1.0,
    "mm": 1.0 / MM_PER_IN, "millimeter": 1.0 / MM_PER_IN,
    "millimetre": 1.0 / MM_PER_IN, "毫米": 1.0 / MM_PER_IN,
    "cm": 10.0 / MM_PER_IN, "centimeter": 10.0 / MM_PER_IN,
    "centimetre": 10.0 / MM_PER_IN, "厘米": 10.0 / MM_PER_IN,
    "pt": 1.0 / PT_PER_IN, "point": 1.0 / PT_PER_IN, "points": 1.0 / PT_PER_IN,
    "磅": 1.0 / PT_PER_IN,
}

_UNIT_ALIASES = {
    "inch.": "in", "ins": "in", "millimetres": "mm", "millimeters": "mm",
    "cms": "cm", "pts": "pt", "点": "pt",
}

_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def _norm_unit(unit):
    if not unit:
        return None
    u = str(unit).strip().lower().rstrip(".")
    u = _UNIT_ALIASES.get(u, u)
    return u if u in LENGTH_UNITS else None


def parse_length(value):
    """Parse ``'174 mm'`` / ``'6.85in'`` / ``'17.4 cm'`` / ``174`` into inches.

    A bare number is assumed to already be inches (matplotlib convention).
    Returns ``None`` when the value cannot be interpreted.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    m = _NUM_RE.search(text.replace(",", ""))
    if not m:
        return None
    number = float(m.group(0))
    unit = _norm_unit(text[m.end():].strip())
    if unit is None:
        return number
    return number * LENGTH_UNITS[unit]


def to_inches(value, unit=None):
    if unit:
        factor = LENGTH_UNITS.get(_norm_unit(unit) or unit)
        if factor is None:
            raise ValueError("unsupported length unit: %r" % (unit,))
        return float(value) * factor
    return parse_length(value)


def to_mm(inches):
    return float(inches) * MM_PER_IN


def to_points(inches):
    return float(inches) * PT_PER_IN


def from_inches(inches, unit="in"):
    factor = LENGTH_UNITS.get(_norm_unit(unit) or unit)
    if factor is None:
        raise ValueError("unsupported length unit: %r" % (unit,))
    return float(inches) / factor


def parse_dpi(value, default=None):
    """Parse ``300`` / ``'300 dpi'`` / ``'300dpi (minimum)'`` -> 300 (float)."""
    if value is None:
        return default
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).lower().replace("×", "x")
    m = _NUM_RE.search(text.replace(",", ""))
    if not m:
        return default
    try:
        dpi = float(m.group(0))
    except ValueError:
        return default
    return dpi if dpi > 0 else default


def px_from_inches(inches, dpi):
    return int(round(float(inches) * float(dpi)))


def inches_from_px(px, dpi):
    if not dpi:
        return None
    return float(px) / float(dpi)


def fmt_in(inches):
    return None if inches is None else round(float(inches), 4)


def fmt_mm(inches):
    return None if inches is None else round(to_mm(inches), 2)


def same_length(a_in, b_in, tol_mm=0.05):
    """True when two lengths agree within ``tol_mm`` millimetres."""
    if a_in is None or b_in is None:
        return False
    return abs(to_mm(a_in) - to_mm(b_in)) <= tol_mm
