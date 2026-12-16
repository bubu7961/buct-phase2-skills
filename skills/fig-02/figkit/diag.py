# -*- coding: utf-8 -*-
"""Uniform ``required / measured / pass`` records.

Every report produced by the three skills (``preflight.json``,
``series_audit.json``, ``label_audit.json``, ``layout_plan.json``) is made of the
same record shape, so a human or an automated grader can read one schema:

    {"name": "dpi", "key": "resolution", "required": 300, "measured": 300.0,
     "pass": true, "detail": "read from TIFF tag 282/283", "tolerance": 0.5}

``pass`` is a real boolean, never a string.  Unknown measurements are
``measured: null`` with ``pass: false`` and an explicit ``detail`` explaining
what could not be measured -- never a silent ``true``.
"""
import math

__all__ = ["record", "report", "all_pass", "format_table", "number_close"]


def number_close(measured, required, tol=0.0, rel=0.0):
    if measured is None or required is None:
        return False
    if isinstance(measured, bool) or isinstance(required, bool):
        return measured == required
    if not isinstance(measured, (int, float)) or not isinstance(required, (int, float)):
        return False
    allowed = abs(float(tol)) + abs(float(rel)) * abs(float(required))
    return abs(float(measured) - float(required)) <= allowed + 1e-12


def record(name, required, measured, passed=None, detail="", key=None,
           tolerance=None, comparator=None):
    """Build one check record.

    *passed* may be passed explicitly; when omitted the record is compared with
    ``==`` for strings/bools and with :func:`number_close` (using *tolerance*)
    for numbers.  A ``None`` measurement always fails.
    """
    if passed is None:
        if measured is None:
            passed = False
            detail = detail or "measurement unavailable"
        elif tolerance is not None:
            passed = number_close(measured, required, tol=tolerance)
        elif isinstance(measured, (int, float)) and isinstance(required, (int, float)):
            passed = number_close(measured, required, tol=1e-9, rel=1e-6)
        elif isinstance(required, (list, tuple)):
            passed = list(measured) == list(required)
        else:
            passed = measured == required
    item = {
        "name": name,
        "required": required,
        "measured": _jsonable(measured),
        "pass": bool(passed),
        "detail": detail,
    }
    if key:
        item["key"] = key
    if tolerance is not None:
        item["tolerance"] = tolerance
    if comparator:
        item["comparator"] = comparator
    return item


def _jsonable(value):
    if isinstance(value, (str, bool)) or value is None:
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return round(value, 6)
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    return str(value)


def all_pass(checks):
    return bool(checks) and all(c.get("pass") for c in checks)


def report(checks, meta=None, include_items=True):
    """Wrap records into the report envelope used by every artifact."""
    checks = list(checks or [])
    failed = [c for c in checks if not c.get("pass")]
    out = {
        "schema": "figkit.report/1",
        "all_pass": all_pass(checks),
        "summary": {
            "total": len(checks),
            "passed": len(checks) - len(failed),
            "failed": len(failed),
            "failed_names": [c.get("name") for c in failed],
        },
        "checks": checks,
    }
    if include_items:
        out["items"] = {c["name"]: {k: c.get(k) for k in
                                    ("required", "measured", "pass", "detail")}
                        for c in checks}
    if meta:
        out.update(meta)
    return out


def format_table(checks):
    rows = []
    for c in checks or []:
        state = "PASS" if c.get("pass") else "FAIL"
        rows.append("%-24s %-28s %-28s %s" % (
            c.get("name", "?"), _short(c.get("required")),
            _short(c.get("measured")), state))
    return "\n".join(rows)


def _short(value, limit=26):
    text = "null" if value is None else str(value)
    if len(text) > limit:
        text = text[:limit - 3] + "..."
    return text
