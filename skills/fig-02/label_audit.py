#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""label_audit.py -- verify that the labels of a produced scientific figure are
exactly the texts the case asked for, in the requested language version.

Two subcommands
---------------
extract   read the case input and write ``labels_required.json``: one record per
          label with the *authoritative* text (zh / en / bilingual), the original
          (possibly wrong) text, the anchor object and the required language.
check     read the produced labels or the produced SVG and compare every label
          after canonicalisation (Unicode NFKC, unit spelling, degree sign,
          superscripts, spacing).  Emits ``label_audit.json`` with per-label
          required/measured/pass and an issue taxonomy.

What is checked (and why each one can be verified)
--------------------------------------------------
missing_label      the label is absent from the produced figure/document
text_mismatch      canonical forms differ
unit_missing/wrong a ``(value, unit)`` pair from the required text is absent, or
                   the same value carries a different unit (1.8 mM vs 1.8 M)
qualifier_dropped  a qualifier (relative / approx / ± / n= / fold ...) present in
                   the required text is absent from the produced label
wrong_language     the produced label violates the requested language version
extra_text         a produced label that the case never asked for

Usage
-----
    python label_audit.py extract --case /input/case.json --out labels_required.json
    python label_audit.py check --labels labels_required.json \
        --actual figure.svg --out label_audit.json --strict
    python label_audit.py normalise --text "37°C, 10uM 的 AQP4"

Exit codes: 0 all_pass, 1 failed checks (with --strict or always for `extract`
errors), 2 usage error.
"""
import argparse
import html
import json
import os
import re
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from figkit import caseio, diag

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_RULES = os.path.join(HERE, "label_rules.json")

LABEL_KEYS = ["labels", "label_table", "label_list", "annotations", "tags",
              "labels_required", "标签", "文字", "标注"]
TRANSLATION_KEYS = ["translations", "translation_table", "bilingual_table",
                    "zh_en", "对照表", "中英对照"]
LANG_KEYS = ["output_language", "language", "target_language", "lang",
             "语言", "输出语言", "版本"]
CORRECT_KEYS = ["correct", "correct_text", "expected", "replacement", "fixed",
                "corrected", "text", "正确文字", "正确", "替换为", "修正为"]
ORIGINAL_KEYS = ["original", "original_text", "wrong", "wrong_text", "before",
                 "原文字", "原文", "错误文字"]
ZH_KEYS = ["zh", "cn", "chinese", "zh_cn", "translation_zh", "中文"]
EN_KEYS = ["en", "english", "translation_en", "英文"]
POS_KEYS = ["position", "bbox", "box", "area", "rect", "区域", "位置"]
ID_KEYS = ["id", "label_id", "key", "name", "编号"]


# ------------------------------------------------------------------- rules ---
def load_rules(path=None):
    rules = caseio.load_json(path or DEFAULT_RULES)
    if not isinstance(rules, dict) or "normalisation" not in rules:
        raise SystemExit("[label_audit] cannot read label rules: %s" % (path or DEFAULT_RULES))
    return rules


def _aliases(rules):
    return (rules.get("units") or {}).get("canonical_aliases") or {}


_NUM_UNIT = re.compile(r"(\d+(?:[.,]\d+)?)\s*([µμ]?[A-Za-z]{1,6}|°C|%|‰)")


def normalise_units(text, rules):
    aliases = _aliases(rules)
    no_space = set((rules.get("normalisation") or {}).get("no_space_units") or [])
    space = bool((rules.get("normalisation") or {}).get("space_before_unit", True))

    def repl(match):
        value, unit = match.group(1), match.group(2)
        canonical = aliases.get(unit) or aliases.get(unit.lower())
        if not canonical:
            return match.group(0)          # unknown unit: never rewrite it
        joiner = "" if (not space or canonical in no_space) else " "
        return value + joiner + canonical
    return _NUM_UNIT.sub(repl, text)


def normalise(text, rules):
    """Canonical comparison form of a label."""
    if text is None:
        return ""
    conf = rules.get("normalisation") or {}
    value = unicodedata.normalize(conf.get("unicode_form") or "NFKC", str(text))
    for source, target in (conf.get("char_map") or {}).items():
        value = value.replace(source, target)
    for space in ("\u00a0", "\u2009", "\u202f", "\u2060"):
        value = value.replace(space, " ")
    value = normalise_units(value, rules)
    value = re.sub(r"\s+", " ", value).strip()
    value = re.sub(r"\s+([,.;:!?)\]}>%‰])", r"\1", value)
    value = re.sub(r"([(\[{<])\s+", r"\1", value)
    return value


def unit_pairs(text, rules):
    """Set of canonical ``(value, unit)`` pairs found in *text*."""
    aliases = _aliases(rules)
    known = set(aliases) | set(aliases.values())
    pairs = set()
    for match in _NUM_UNIT.finditer(normalise(text, rules)):
        value, unit = match.group(1), match.group(2)
        canonical = aliases.get(unit) or aliases.get(unit.lower())
        if not canonical:
            if unit not in known:
                continue
            canonical = unit
        pairs.add((value, canonical))
    return pairs


def script_flags(text, rules):
    """Which scripts a string actually uses (Han / Latin letters)."""
    conf = rules.get("language") or {}
    han = bool(re.findall(conf.get("han_regex") or "[\u4e00-\u9fff]", text or ""))
    latin = bool(re.findall(r"[A-Za-z]", text or ""))
    return {"han": han, "latin": latin}


def detect_language(text, rules):
    flags = script_flags(text, rules)
    if flags["han"] and flags["latin"]:
        return "mixed"
    if flags["han"]:
        return "zh"
    if flags["latin"]:
        return "latin"
    return "neutral"


# ------------------------------------------------------------------ reading --
def _language_mode(case, labels):
    raw = None
    for key in LANG_KEYS:
        found, value = caseio.settle(case, [key], None)
        if found and value:
            raw = str(value).strip().lower()
            break
    mapping = {
        "bilingual": "bilingual", "双语": "bilingual", "中英": "bilingual",
        "中英双语": "bilingual", "both": "bilingual", "zh+en": "bilingual",
        "en+zh": "bilingual", "en_zh": "bilingual", "zh_en": "bilingual",
        "english": "en", "en": "en", "英文": "en", "英语": "en",
        "chinese": "zh", "zh": "zh", "中文": "zh", "汉语": "zh", "cn": "zh",
    }
    if raw in mapping:
        return mapping[raw]
    if any(label.get("zh") and label.get("en") for label in labels):
        return "bilingual"
    if labels and all(not label.get("zh") for label in labels):
        return "en"
    return "zh"


def _label_records(raw, language_mode):
    records = []
    items = raw
    if isinstance(raw, dict):
        items = [dict(value, id=key) if isinstance(value, dict) else
                 {"id": key, "text": str(value)} for key, value in raw.items()]
    for index, item in enumerate(caseio.as_list(items)):
        if isinstance(item, str):
            item = {"text": item}
        if not isinstance(item, dict):
            continue
        label_id = str(caseio.pick(item, ID_KEYS) or ("L%02d" % (index + 1)))
        zh = caseio.pick(item, ZH_KEYS)
        en = caseio.pick(item, EN_KEYS)
        correct = caseio.pick(item, CORRECT_KEYS)
        if isinstance(correct, dict):
            zh = zh or caseio.pick(correct, ZH_KEYS)
            en = en or caseio.pick(correct, EN_KEYS)
            correct = caseio.pick(correct, ["text", "value", "字符"])
        if zh is None and en is None and correct is None:
            continue
        if language_mode == "bilingual" and (zh is None or en is None) and correct:
            # a single string in bilingual mode: use it for both slots verbatim
            zh = zh if zh is not None else correct
            en = en if en is not None else correct
        records.append({
            "id": label_id,
            "object": str(caseio.pick(item, ["object", "object_id", "anchor", "target",
                                             "对象", "对应对象"]) or ""),
            "original": str(caseio.pick(item, ORIGINAL_KEYS) or ""),
            "zh": str(zh) if zh is not None else None,
            "en": str(en) if en is not None else None,
            "language_mode": language_mode,
            "position": caseio.pick(item, POS_KEYS),
            "max_lines": caseio.as_int(caseio.pick(item, ["max_lines", "lines", "行数"]), None),
            "keep_together": [str(t) for t in caseio.as_list(
                caseio.pick(item, ["keep_together", "no_break", "不换行"])) if t],
            "notes": str(caseio.pick(item, ["notes", "note", "说明"]) or ""),
        })
    return records


def extract_labels(case):
    """Normalise the case input into the label table used by every later step."""
    raw = None
    for key in LABEL_KEYS:
        found, value = caseio.settle(case, [key], None)
        if found and value:
            raw = value
            break
    translations = None
    for key in TRANSLATION_KEYS:
        found, value = caseio.settle(case, [key], None)
        if found and value:
            translations = value
            break
    if raw is None and isinstance(translations, dict):
        raw = [{"id": "T%02d" % (i + 1), "zh": k, "en": v}
               for i, (k, v) in enumerate(translations.items())]
    records = _label_records(raw, "bilingual" if isinstance(translations, dict) else "zh")
    language_mode = _language_mode(case, records)
    for record in records:
        record["language_mode"] = language_mode
        if language_mode == "bilingual":
            record["expected"] = [t for t in (record.get("zh"), record.get("en")) if t]
        elif language_mode == "en":
            record["expected"] = [record.get("en") or record.get("zh") or ""]
            record["expected"] = [t for t in record["expected"] if t]
        else:
            record["expected"] = [record.get("zh") or record.get("en") or ""]
            record["expected"] = [t for t in record["expected"] if t]
        record.setdefault("expected", [])
    return {
        "schema": "figkit.labels-required/1",
        "case_id": _case_id(case),
        "language_mode": language_mode,
        "labels": records,
        "warnings": [] if records else ["no label table could be read from the case"],
    }


def _case_id(case):
    for key in ["case_id", "caseId", "task_id", "slug", "id"]:
        found, value = caseio.settle(case, [key], None)
        if found and isinstance(value, (str, int)) and str(value).strip():
            return str(value).strip()
    return None


# ------------------------------------------------------------- produced text --
def load_actual(path):
    """Read produced labels from JSON, plain text lines, or an SVG figure."""
    lower = path.lower()
    if lower.endswith(".svg"):
        text = caseio.load_text(path)
        texts = []
        for match in re.finditer(r"<text\b[^>]*>(.*?)</text>", text, re.S):
            inner = re.sub(r"<[^>]+>", "", match.group(1))
            inner = html.unescape(inner).strip()
            if inner:
                texts.append(inner)
        # one node per glyph run in matplotlib; keep document order
        return {"source": os.path.abspath(path), "kind": "svg", "texts": texts}
    if lower.endswith((".json", ".yaml", ".yml")):
        data = caseio.load_json(path)
        return {"source": os.path.abspath(path), "kind": "json",
                "texts": _flatten_texts(data)}
    text = caseio.load_text(path)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return {"source": os.path.abspath(path), "kind": "text", "texts": lines}


def _flatten_texts(data):
    out = []

    def walk(node):
        if isinstance(node, str):
            if node.strip():
                out.append(node.strip())
        elif isinstance(node, dict):
            for key in ("texts", "labels", "text", "value"):
                if key in node:
                    walk(node[key])
                    return
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk(data)
    return out


# ------------------------------------------------------------------- checks --
def _tokens(text):
    return set(re.findall(r"[\u4e00-\u9fff]|[A-Za-zµμ]+|\d+(?:\.\d+)?", text or ""))


def match_label(record, actual_texts, document_text, rules):
    """Find the produced text that best represents *record*."""
    best, best_score = None, -1.0
    for candidate in actual_texts:
        canon = normalise(candidate, rules)
        score = 0.0
        if record.get("id") and record["id"] and record["id"] in (candidate or ""):
            score += 0.2
        for variant in record.get("expected") or []:
            target = normalise(variant, rules)
            if target and target in canon:
                score += 1.0
            elif target:
                target_tokens = _tokens(target)
                if target_tokens:
                    score += len(target_tokens & _tokens(canon)) / float(len(target_tokens))
        if score > best_score:
            best, best_score = candidate, score
    if best is not None and best_score >= 0.5:
        return best, best_score
    return None, best_score


def check_labels(required, actual, rules):
    texts = actual.get("texts") or []
    document = normalise("\n".join(texts), rules)
    mode = required.get("language_mode") or "zh"
    checks, details, issues_all = [], [], []

    checks.append(diag.record(
        "document.readable", "produced text found", len(texts), len(texts) > 0,
        "text nodes extracted from %s" % os.path.basename(actual.get("source") or "")))
    checks.append(diag.record(
        "labels.count", len(required.get("labels") or []),
        len(required.get("labels") or []),
        bool(required.get("labels")), "labels declared by the case"))

    for record in required.get("labels") or []:
        variant_checks = []
        issues = []
        matched, score = match_label(record, texts, document, rules)
        canonical_actual = normalise(matched, rules) if matched else ""
        missing = [v for v in record.get("expected") or []
                   if normalise(v, rules) not in document]
        if missing:
            issues.append("missing_label" if not matched else "text_mismatch")
        # qualifiers and units are checked against the matched text when present,
        # otherwise against the whole document (finite, explicit fallback)
        scope = (canonical_actual + "\n" + document) if canonical_actual else document
        qualifiers = (rules.get("qualifiers") or {}).get("tokens") or []
        dropped = []
        for qualifier in qualifiers:
            q = normalise(qualifier, rules)
            if not q:
                continue
            expected_hit = any(q in normalise(v, rules) for v in record.get("expected") or [])
            if expected_hit and q not in scope:
                dropped.append(qualifier)
        if dropped:
            issues.append("qualifier_dropped")
        expected_units = set()
        for variant in record.get("expected") or []:
            expected_units |= unit_pairs(variant, rules)
        actual_units = unit_pairs(matched or "", rules) | unit_pairs(document, rules)
        unit_missing = sorted([list(p) for p in expected_units - actual_units])
        unit_wrong = []
        for value, unit in expected_units - actual_units:
            for a_value, a_unit in actual_units:
                if a_value == value and a_unit != unit:
                    unit_wrong.append({"value": value, "expected": unit, "measured": a_unit})
        if unit_missing:
            issues.append("unit_missing")
        if unit_wrong:
            issues.append("unit_wrong")
        # language version: compare script requirements, not a guess from the text
        produced = scope
        measured_flags = script_flags(produced, rules)
        expected_flags = {"han": False, "latin": False}
        for variant in record.get("expected") or []:
            flags = script_flags(variant, rules)
            expected_flags["han"] = expected_flags["han"] or flags["han"]
            expected_flags["latin"] = expected_flags["latin"] or flags["latin"]
        measured_lang = detect_language(produced, rules)
        expected_lang = mode if mode != "bilingual" else "mixed"
        language_ok = True
        if mode == "en" and measured_flags["han"]:
            language_ok = False
        elif mode == "zh" and expected_flags["han"] and not measured_flags["han"]:
            language_ok = False
        elif mode == "bilingual":
            if expected_flags["han"] and not measured_flags["han"]:
                language_ok = False
            if expected_flags["latin"] and not measured_flags["latin"]:
                language_ok = False
        if not language_ok:
            issues.append("wrong_language")

        passed = not issues
        details.append({
            "id": record.get("id"),
            "object": record.get("object"),
            "expected": record.get("expected"),
            "canonical_expected": [normalise(v, rules) for v in record.get("expected") or []],
            "matched_text": matched,
            "canonical_measured": canonical_actual,
            "match_score": round(score, 3) if score is not None else None,
            "missing_variants": missing,
            "units_expected": sorted([list(p) for p in expected_units]),
            "units_measured": sorted([list(p) for p in actual_units]),
            "unit_missing": unit_missing,
            "unit_wrong": unit_wrong,
            "qualifiers_dropped": dropped,
            "language_expected": mode,
            "language_measured": measured_lang,
            "issues": issues,
            "pass": passed,
        })
        checks.append(diag.record(
            "%s.text" % record.get("id"), record.get("expected"),
            matched, not missing,
            "canonical comparison; missing varieties: %s" % missing if missing
            else "all required variants present"))
        checks.append(diag.record(
            "%s.units" % record.get("id"), sorted([list(p) for p in expected_units]),
            sorted([list(p) for p in actual_units]), not unit_missing and not unit_wrong,
            "unit pairs compared as (value, canonical unit)"))
        checks.append(diag.record(
            "%s.qualifiers" % record.get("id"), "none dropped",
            "dropped: %s" % dropped if dropped else "none", not dropped,
            "scientific qualifiers must survive the relabelling"))
        checks.append(diag.record(
            "%s.language" % record.get("id"), expected_lang,
            measured_lang, language_ok,
            "requested language version is a hard constraint"))
        issues_all.extend("%s:%s" % (record.get("id"), issue) for issue in issues)

    # extra text that no label asked for (informational, never fatal on its own)
    used = {normalise(d.get("matched_text"), rules) for d in details if d.get("matched_text")}
    extras = [t for t in texts if normalise(t, rules) not in used
              and len(normalise(t, rules)) > 3
              and not re.fullmatch(r"[\d.,\-+%() ]+", normalise(t, rules))]
    checks.append(diag.record(
        "labels.extra_text", "only labels asked for by the case", len(extras),
        True, "measured as a warning: %s" % extras[:5], key="warning"))

    report = diag.report(checks, meta={
        "case_id": required.get("case_id"),
        "language_mode": mode,
        "source": actual.get("source"),
        "labels": details,
        "issues": issues_all,
        "schema": "figkit.label-audit/1",
    })
    return report


# --------------------------------------------------------------------- CLI ---
def cmd_extract(args):
    case = caseio.load_json(args.case)
    if not isinstance(case, dict) or not case:
        sys.stderr.write("[label_audit] cannot read case json: %s\n" % args.case)
        return 2
    table = extract_labels(case)
    caseio.write_json(args.out, table)
    print("[label_audit] wrote %s (mode=%s, %d labels)"
          % (args.out, table["language_mode"], len(table["labels"])))
    if table["warnings"]:
        for warning in table["warnings"]:
            sys.stderr.write("[label_audit] warning: %s\n" % warning)
        return 1
    return 0


def cmd_check(args):
    rules = load_rules(args.rules)
    if args.labels:
        required = caseio.load_json(args.labels)
    elif args.case:
        case = caseio.load_json(args.case)
        required = extract_labels(case)
    else:
        sys.stderr.write("[label_audit] need --labels or --case\n")
        return 2
    if not isinstance(required, dict) or not required.get("labels"):
        sys.stderr.write("[label_audit] label table is empty; run extract first\n")
        return 2
    if not os.path.isfile(args.actual):
        sys.stderr.write("[label_audit] produced labels not found: %s\n" % args.actual)
        return 2
    actual = load_actual(args.actual)
    report = check_labels(required, actual, rules)
    caseio.write_json(args.out, report)
    if not args.quiet:
        print(diag.format_table(report["checks"]))
        for detail in report["labels"]:
            if not detail["pass"]:
                print("  [%s] %s -> issues %s" % (detail["id"], detail["matched_text"],
                                                  detail["issues"]))
        print("[label_audit] wrote %s  all_pass=%s (%d/%d)"
              % (args.out, report["all_pass"], report["summary"]["passed"],
                 report["summary"]["total"]))
    if args.strict:
        return 0 if report["all_pass"] else 1
    return 0


def cmd_normalise(args):
    rules = load_rules(args.rules)
    print(normalise(args.text, rules))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Check scientific figure labels against the case's correct texts.")
    sub = parser.add_subparsers(dest="command")

    p_ex = sub.add_parser("extract", help="case.json -> labels_required.json")
    p_ex.add_argument("--case", required=True)
    p_ex.add_argument("--out", required=True)
    p_ex.set_defaults(func=cmd_extract)

    p_ch = sub.add_parser("check", help="labels_required.json + produced text -> audit")
    p_ch.add_argument("--labels", default=None)
    p_ch.add_argument("--case", default=None)
    p_ch.add_argument("--actual", required=True, help="produced svg/json/txt")
    p_ch.add_argument("--out", default="label_audit.json")
    p_ch.add_argument("--rules", default=None)
    p_ch.add_argument("--strict", action="store_true")
    p_ch.add_argument("--quiet", action="store_true")
    p_ch.set_defaults(func=cmd_check)

    p_no = sub.add_parser("normalise", help="print the canonical form of a label")
    p_no.add_argument("--text", required=True)
    p_no.add_argument("--rules", default=None)
    p_no.set_defaults(func=cmd_normalise)

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
