#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""result_builder.py -- assemble the platform's ``result.json`` from files that
really exist, using the ``output_contract`` declared by the case input.

Why a script instead of "the model writes it by hand": a result.json that names
a file which was never produced, or that omits a contract field, is worse than no
result at all.  This builder resolves every declared field against the output
directory, hashes the files it found, and marks the run ``partial`` when
something is missing instead of inventing a value.

It also accepts the audit reports produced by this package
(``style_validation.json`` / ``series_audit.json`` ...) and copies their
``all_pass`` verdict into a ``checks`` block, so result.json and the reports can
never contradict each other.

Usage
-----
    python result_builder.py --case /input/case.json --outputs /app/output \
        --out /app/output/result.json [--audit series_audit.json] \
        [--field figures="*.svg"]

    python result_builder.py --validate /app/output/result.json \
        --case /input/case.json --outputs /app/output

Exit codes: 0 ok, 1 a required output is missing (or validation failed), 2 usage.
"""
import argparse
import datetime
import fnmatch
import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from figkit import caseio

SCHEMA = "figkit.result/1"
CONTRACT_KEYS = ["output_contract", "outputContract", "outputs_contract",
                 "expected_outputs", "outputs", "result_contract", "输出契约"]
FIELD_NAME_KEYS = ["name", "field", "key", "id", "输出字段"]
FIELD_PATH_KEYS = ["path", "file", "file_name", "filename", "pattern", "glob", "输出"]

KNOWN_EXTS = ["svg", "png", "tif", "tiff", "pdf", "eps", "json", "csv", "txt",
              "md", "html", "yaml", "yml"]


# ------------------------------------------------------------------ parsing --
def load_contract(case):
    """Normalise the case's output contract into ``[(field, spec)]``."""
    raw = None
    for key in CONTRACT_KEYS:
        found, value = caseio.settle(case, [key], None)
        if found and value:
            raw = value
            break
    entries = []
    if isinstance(raw, dict):
        for name, spec in raw.items():
            entries.append((str(name), _spec(spec)))
    elif isinstance(raw, list):
        for index, item in enumerate(raw):
            if isinstance(item, str):
                entries.append((item, {"required": True}))
            elif isinstance(item, dict):
                name = caseio.pick(item, FIELD_NAME_KEYS)
                if name is None:
                    name = "output_%d" % (index + 1)
                entries.append((str(name), _spec(item)))
    # de-duplicate while keeping order
    seen, unique = set(), []
    for name, spec in entries:
        if name in seen:
            continue
        seen.add(name)
        unique.append((name, spec))
    return unique


def _spec(value):
    if isinstance(value, dict):
        spec = dict(value)
        return {
            "required": caseio.as_bool(caseio.pick(spec, ["required", "mandatory", "必交"]), True),
            "path": caseio.pick(spec, FIELD_PATH_KEYS),
            "pattern": caseio.pick(spec, ["pattern", "glob"]),
            "format": caseio.pick(spec, ["format", "type", "ext", "扩展名"]),
            "description": caseio.pick(spec, ["description", "desc", "说明"]) or "",
        }
    text = str(value or "")
    spec = {"required": "optional" not in text.lower() and "可选" not in text,
            "path": None, "pattern": None, "format": None, "description": text}
    if any(text.lower().endswith("." + ext) for ext in KNOWN_EXTS):
        spec["path"] = text.strip()
    return spec


def _norm(text):
    return "".join(ch for ch in str(text).lower() if ch.isalnum())


def resolve(field, spec, outputs_dir, extra_fields):
    """Find the real file for one contract field.  Returns absolute path or None."""
    candidates = []
    if field in extra_fields:
        candidates.append(extra_fields[field])
    for key in ("path", "pattern"):
        if spec.get(key):
            candidates.append(str(spec[key]))
    candidates.append(field)
    if spec.get("format"):
        candidates.append("%s.%s" % (field, str(spec["format"]).lstrip(".")))
    for candidate in candidates:
        if not candidate:
            continue
        candidate = candidate.replace("\\", "/")
        path = candidate if os.path.isabs(candidate) else os.path.join(outputs_dir, candidate)
        if os.path.isfile(path):
            return os.path.abspath(path)
        hits = sorted(glob.glob(path))
        hits = [h for h in hits if os.path.isfile(h)]
        if hits:
            return os.path.abspath(hits[0])
        if any(ch in candidate for ch in "*?["):
            hits = sorted(glob.glob(os.path.join(outputs_dir, "**", candidate),
                                    recursive=True))
            if hits:
                return os.path.abspath(hits[0])
    # fuzzy: match the normalised stem of any file in the output directory
    wanted = _norm(field)
    pool = []
    for root, _dirs, files in os.walk(outputs_dir):
        for name in files:
            pool.append(os.path.join(root, name))
    exact, partial = [], []
    for path in pool:
        stem = _norm(os.path.splitext(os.path.basename(path))[0])
        if stem == wanted or _norm(os.path.basename(path)) == wanted:
            exact.append(path)
        elif wanted and (wanted in stem or stem in wanted):
            partial.append(path)
    for group in (exact, partial):
        if group:
            group.sort(key=lambda p: (KNOWN_EXTS.index(p.rsplit(".", 1)[-1].lower())
                                      if p.rsplit(".", 1)[-1].lower() in KNOWN_EXTS
                                      else 99))
            return os.path.abspath(group[0])
    return None


# ------------------------------------------------------------------ building --
def build(case, outputs_dir, audits, extra_fields, skill):
    fields = load_contract(case)
    case_id = None
    for key in ["case_id", "caseId", "task_id", "slug", "id"]:
        found, value = caseio.settle(case, [key], None)
        if found and isinstance(value, (str, int)) and str(value).strip():
            case_id = str(value).strip()
            break

    resolved, missing, files = {}, [], []
    for name, spec in fields:
        path = resolve(name, spec, outputs_dir, extra_fields)
        resolved[name] = path
        if path is None:
            if spec.get("required", True):
                missing.append(name)
            continue
        files.append({
            "field": name,
            "name": os.path.basename(path),
            "path": caseio.relpath(path, outputs_dir),
            "bytes": os.path.getsize(path),
            "sha256": caseio.sha256_file(path),
            "format": path.rsplit(".", 1)[-1].lower() if "." in path else "",
        })

    checks = {"all_pass": None, "reports": {}}
    for audit in audits or []:
        data = caseio.load_json(audit)
        if not isinstance(data, dict) or not data:
            checks["reports"][os.path.basename(audit)] = {"readable": False}
            continue
        checks["reports"][os.path.basename(audit)] = {
            "readable": True,
            "all_pass": data.get("all_pass"),
            "summary": data.get("summary"),
        }
    verdicts = [v.get("all_pass") for v in checks["reports"].values()
                if isinstance(v, dict) and v.get("all_pass") is not None]
    checks["all_pass"] = (all(verdicts) if verdicts else None)

    result = {
        "schema": SCHEMA,
        "case_id": case_id,
        "skill": skill,
        "status": "partial" if missing else "complete",
        "generated_at": datetime.datetime.now(datetime.timezone.utc)
                        .strftime("%Y-%m-%dT%H:%M:%SZ"),
        "outputs_dir": os.path.abspath(outputs_dir),
        "contract_fields": [{"name": n, "required": s.get("required", True),
                             "description": s.get("description") or ""}
                            for n, s in fields],
        "outputs": {name: (caseio.relpath(path, outputs_dir) if path else None)
                    for name, path in resolved.items()},
        "files": files,
        "checks": checks,
        "limitations": [],
        "environment": {
            "python": sys.version.split()[0],
            "platform": sys.platform,
            "builder": "result_builder.py",
        },
    }
    for name, path in resolved.items():        # flat aliases for lenient readers
        if path is not None and name not in result:
            result[name] = caseio.relpath(path, outputs_dir)
    if missing:
        result["limitations"].append(
            "required output fields not found in %s: %s" % (outputs_dir, ", ".join(missing)))
    if not case_id:
        result["limitations"].append(
            "case input declared no case_id; result.json carries null instead of a guess")
    if not checks["reports"]:
        result["limitations"].append(
            "no audit report was supplied, so checks.all_pass is null")
    return result, missing


def cmd_build(args):
    case = caseio.load_json(args.case)
    if not isinstance(case, dict) or not case:
        sys.stderr.write("[result_builder] cannot read case json: %s\n" % args.case)
        return 2
    if not os.path.isdir(args.outputs):
        sys.stderr.write("[result_builder] output directory does not exist: %s\n"
                         % args.outputs)
        return 2
    extra = {}
    for pair in args.field or []:
        if "=" not in pair:
            sys.stderr.write("[result_builder] --field expects NAME=PATTERN, got %r\n" % pair)
            return 2
        name, pattern = pair.split("=", 1)
        extra[name.strip()] = os.path.join(args.outputs, pattern.strip()) \
            if not os.path.isabs(pattern.strip()) else pattern.strip()
    result, missing = build(case, args.outputs, args.audit, extra, args.skill)
    caseio.write_json(args.out, result)
    print("[result_builder] wrote %s (status=%s, %d/%d contract fields resolved)"
          % (args.out, result["status"], len(result["files"]),
             len(result["contract_fields"])))
    if missing:
        sys.stderr.write("[result_builder] missing required outputs: %s\n"
                         % ", ".join(missing))
        return 0 if args.allow_missing else 1
    return 0


# ---------------------------------------------------------------- validation --
def cmd_validate(args):
    result = caseio.load_json(args.validate)
    if not isinstance(result, dict) or not result:
        sys.stderr.write("[result_builder] cannot read result json: %s\n" % args.validate)
        return 2
    case = caseio.load_json(args.case)
    problems = []
    if not result.get("case_id"):
        problems.append("case_id is missing or empty")
    declared = result.get("contract_fields") or []
    outputs = result.get("outputs") or {}
    for item in declared:
        name = item.get("name")
        if item.get("required", True) and not outputs.get(name):
            problems.append("required field %r is not resolved" % name)
        elif outputs.get(name):
            path = outputs[name]
            if not os.path.isfile(os.path.join(args.outputs, path)
                                  if not os.path.isabs(path) else path):
                problems.append("field %r points at a missing file: %s" % (name, path))
    for item in result.get("files") or []:
        path = os.path.join(args.outputs, item.get("path") or "")
        if not os.path.isfile(path):
            problems.append("file entry %r does not exist: %s" % (item.get("name"), path))
    if case and load_contract(case):
        case_fields = [name for name, _ in load_contract(case)]
        for name in case_fields:
            if name not in outputs:
                problems.append("case contract field %r is absent from result.json" % name)
    if problems:
        print("[result_builder] result.json validation failed:")
        for problem in problems:
            print("  - %s" % problem)
        return 1
    print("[result_builder] result.json is valid: case_id=%s, %d field(s), %d file(s)"
          % (result.get("case_id"), len(declared), len(result.get("files") or [])))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Build or validate the platform result.json from real output files.")
    parser.add_argument("--case", default="/input/case.json",
                        help="case input json (default /input/case.json)")
    parser.add_argument("--outputs", default="/app/output",
                        help="directory that holds the produced files")
    parser.add_argument("--out", default=None, help="result.json to write")
    parser.add_argument("--audit", action="append", default=[],
                        help="audit/preflight json to summarise in checks")
    parser.add_argument("--field", action="append", default=[],
                        metavar="NAME=PATTERN", help="override a field's file pattern")
    parser.add_argument("--skill", default="scientific-figure-series-style",
                        help="skill identifier recorded in result.json")
    parser.add_argument("--allow-missing", action="store_true",
                        help="exit 0 even when a required field is unresolved")
    parser.add_argument("--validate", default=None, metavar="RESULT_JSON",
                        help="validate an existing result.json instead of building")
    args = parser.parse_args(argv)
    if args.validate:
        return cmd_validate(args)
    if not args.out:
        args.out = os.path.join(args.outputs, "result.json")
    return cmd_build(args)


if __name__ == "__main__":
    sys.exit(main())
