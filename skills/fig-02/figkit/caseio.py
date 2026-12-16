# -*- coding: utf-8 -*-
"""Tolerant JSON / case-file I/O.

Hidden test cases are authored by many people, so key names, nesting depth and
value spelling differ from case to case.  Every helper in this module therefore
degrades to a documented default instead of raising, and callers can ask
"what did the case say about key X" without knowing whether X sits at the top
level, under ``requirements`` / ``export`` / ``spec``, or under a Chinese key.

Design rules
------------
* ``load_json`` accepts a UTF-8 BOM, ``//`` and ``/* */`` comments and trailing
  commas (all of which occur in hand-written case files).
* ``pick`` matches keys case-insensitively and ignores ``-`` / ``_`` / spaces,
  so ``file_name``, ``FileName`` and ``file name`` all resolve to one entry.
* ``settle`` searches nested dictionaries (breadth-first, bounded depth) and
  returns the first match, which lets a caller stay agnostic about nesting.
* Nothing here ever invents a value: a missing key yields the caller's default.
"""
import hashlib
import json
import os
import re

__all__ = [
    "load_json", "load_text", "write_json", "write_text",
    "normalise_key", "pick", "settle", "as_float", "as_int", "as_bool",
    "as_list", "sha256_file", "ensure_dir", "relpath",
]

_BOM = "\ufeff"


# ---------------------------------------------------------------- reading ----
def load_text(path):
    """Read *path* as UTF-8 (with BOM tolerance) and normalise newlines."""
    with open(path, "rb") as fh:
        raw = fh.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc).replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeDecodeError:
            continue
    raise ValueError("cannot decode %s as text" % path)


def _strip_json_noise(text):
    """Remove comments and trailing commas without touching strings."""
    out = []
    i, n = 0, len(text)
    in_str = False
    esc = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
            continue
        out.append(ch)
        i += 1
    cleaned = "".join(out)
    # trailing commas before } or ]
    cleaned = re.sub(r",(\s*[}\]])", r"\1", cleaned)
    return cleaned


def load_json(path, default=None):
    """Load JSON tolerantly.  Returns *default* (or {}) when unreadable.

    If the file is not JSON at all (e.g. prose), the caller still gets a dict
    carrying the raw text under ``_raw_text`` so a skill can fall back to
    reading the accompanying ``task.md``.
    """
    if not path or not os.path.isfile(path):
        return {} if default is None else default
    text = load_text(path).strip()
    if not text:
        return {} if default is None else default
    try:
        return json.loads(text)
    except ValueError:
        pass
    try:
        return json.loads(_strip_json_noise(text))
    except ValueError:
        if default is None:
            return {"_raw_text": text, "_source": os.path.abspath(path)}
        return default


# ---------------------------------------------------------------- writing ----
def ensure_dir(path):
    if path:
        os.makedirs(path, exist_ok=True)
    return path


def write_json(path, obj, indent=2):
    ensure_dir(os.path.dirname(os.path.abspath(path)))
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=indent, sort_keys=False)
        fh.write("\n")
    return path


def write_text(path, text):
    ensure_dir(os.path.dirname(os.path.abspath(path)))
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return path


# ------------------------------------------------------------------ keys ----
def normalise_key(key):
    return re.sub(r"[\s_\-./]+", "", str(key)).lower()


def pick(mapping, keys, default=None):
    """Return the first value found for any of *keys* (name-insensitive)."""
    if not isinstance(mapping, dict):
        return default
    index = {}
    for k in mapping:
        index.setdefault(normalise_key(k), k)
    for key in keys:
        hit = index.get(normalise_key(key))
        if hit is not None:
            return mapping[hit]
    return default


def pick_key(mapping, keys):
    """Like :func:`pick` but returns ``(matched_key, value)`` or ``(None, None)``."""
    if not isinstance(mapping, dict):
        return None, None
    for key in keys:
        if normalise_key(key) in {normalise_key(k) for k in mapping}:
            for k in mapping:
                if normalise_key(k) == normalise_key(key):
                    return k, mapping[k]
    return None, None


def settle(data, keys, default=None, max_depth=4):
    """Breadth-first search for *keys* anywhere in nested dicts/lists.

    Returns ``(found_key, value)``; ``(None, default)`` when absent.  Lists of
    dicts are searched too, because case files often use
    ``{"requirements": {"export": [{...}]}}``.
    """
    if not isinstance(data, (dict, list)):
        return None, default
    frontier = [(data, 0)]
    while frontier:
        node, depth = frontier.pop(0)
        if isinstance(node, dict):
            hit, value = pick_key(node, keys)
            if hit is not None:
                return hit, value
            if depth < max_depth:
                for child in node.values():
                    if isinstance(child, (dict, list)):
                        frontier.append((child, depth + 1))
        elif isinstance(node, list):
            if depth < max_depth:
                for child in node:
                    if isinstance(child, (dict, list)):
                        frontier.append((child, depth + 1))
    return None, default


# ----------------------------------------------------------------- values ----
_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def as_float(value, default=None):
    """Parse a number from int/float/str such as ``'300 dpi'`` or ``'6.85 in'``."""
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        m = _NUM_RE.search(value.replace(",", ""))
        if m:
            try:
                return float(m.group(0))
            except ValueError:
                return default
    return default


def as_int(value, default=None):
    f = as_float(value, None)
    return default if f is None else int(round(f))


_TRUE = {"1", "true", "yes", "y", "on", "是", "需要", "要求", "允许", "启用", "有"}
_FALSE = {"0", "false", "no", "n", "off", "否", "不需要", "不要求", "禁止", "禁用", "无"}


def as_bool(value, default=None):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        token = value.strip().lower()
        if token in _TRUE:
            return True
        if token in _FALSE:
            return False
    return default


def as_list(value):
    """Normalise a scalar / dict / list into a list (never None)."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, dict):
        return [value]
    return [value]


# ------------------------------------------------------------------- misc ----
def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            blob = fh.read(chunk)
            if not blob:
                break
            h.update(blob)
    return h.hexdigest()


def relpath(path, start=None):
    try:
        return os.path.relpath(path, start or os.getcwd()).replace(os.sep, "/")
    except ValueError:
        return os.path.abspath(path).replace(os.sep, "/")
