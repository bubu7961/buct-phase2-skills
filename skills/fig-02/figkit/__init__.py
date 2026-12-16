# -*- coding: utf-8 -*-
"""figkit — small, dependency-light helpers shared by the three 科研绘图 skills.

The package deliberately avoids matplotlib: every module below must be importable
with the standard library alone (Pillow is optional and imported lazily), so the
same code runs in a bare verification container and on a workstation.

Modules
-------
caseio        tolerant JSON/case reading, key aliasing, hashing, writing helpers
units         length / resolution conversions and requirement-value parsing
palette       sRGB / CIELAB conversion, palette extraction, WCAG contrast
inspect_file  *measured* properties of a produced TIFF / PDF / EPS / PNG file
diag          uniform `required / measured / pass` check records and reports
textmetrics   font-metric based wrapping and box fitting (Pillow, optional)

Nothing here performs scientific reasoning; it only measures and reports facts
about files that really exist on disk.
"""

__version__ = "1.0.0"
__all__ = ["caseio", "units", "palette", "inspect_file", "diag", "textmetrics"]
