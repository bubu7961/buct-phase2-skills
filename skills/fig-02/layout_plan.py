#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""layout_plan.py -- decide line breaks, font size and bounding boxes for labels
*before* an image is generated, then re-check the produced SVG against the plan.

Why this exists: the hard part of bilingual relabelling is not translating but
fitting "相对水通量（对照 = 1.00） / Relative water flux (control = 1.00)" into a
24 mm wide slot without covering the bars.  This script measures the real text
with font metrics, picks the largest size from a documented ladder that still
fits the line budget, and reports an actionable failure instead of letting the
image model shrink text to 3 pt or overlap the graphics.

Subcommands
-----------
plan       labels_required.json + canvas -> layout_plan.json (per-label lines,
           size, bbox, fit verdict, recommended action)
check-svg  layout_plan.json + produced SVG -> checks that every planned line is
           really present, inside the viewBox, and not overlapping another text

Usage
-----
    python layout_plan.py plan --labels labels_required.json \
        --canvas 174x130mm --dpi 300 --out layout_plan.json --strict
    python layout_plan.py check-svg --plan layout_plan.json \
        --svg figure.svg --out layout_svg_check.json --strict

Exit codes: 0 all labels fit / SVG matches, 1 at least one problem, 2 usage.
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from figkit import caseio, diag, textmetrics, units

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_RULES = os.path.join(HERE, "label_rules.json")


# ------------------------------------------------------------------ helpers --
def parse_canvas(spec, dpi, width_mm=None, height_mm=None):
    """Accept ``174x130mm`` / ``6.85x5.12in`` / ``174,130`` (mm assumed)."""
    width_in = height_in = None
    if spec:
        match = re.match(r"\s*([\d.]+)\s*[x×,*]\s*([\d.]+)\s*([a-zA-Z\"]*)\s*$", spec)
        if match:
            a, b, unit = float(match.group(1)), float(match.group(2)), match.group(3) or "mm"
            width_in = units.to_inches(a, unit)
            height_in = units.to_inches(b, unit)
        else:
            value = units.parse_length(spec)
            if value:
                width_in = height_in = value
    if width_mm:
        width_in = units.to_inches(width_mm, "mm")
    if height_mm:
        height_in = units.to_inches(height_mm, "mm")
    width_in = width_in or units.to_inches(174, "mm")
    height_in = height_in or units.to_inches(130, "mm")
    return {
        "width_in": round(width_in, 4),
        "height_in": round(height_in, 4),
        "width_mm": round(units.to_mm(width_in), 2),
        "height_mm": round(units.to_mm(height_in), 2),
        "width_px": units.px_from_inches(width_in, dpi),
        "height_px": units.px_from_inches(height_in, dpi),
        "dpi": int(dpi),
    }


def label_text(record, layout_rules):
    """Text to lay out, plus the paragraph structure imposed by the mode."""
    mode = record.get("language_mode") or "zh"
    if mode == "bilingual" and record.get("zh") and record.get("en"):
        if record["zh"].strip() == record["en"].strip():
            return [record["zh"]]
        return [record["zh"], record["en"]]
    if record.get("expected"):
        return [record["expected"][0]]
    return [record.get("zh") or record.get("en") or ""]


def _box_from_position(position, canvas, default_box):
    """Interpret a case-provided position.  Keys with mm/px decide the unit."""
    if not isinstance(position, dict):
        return default_box, "auto (no position given)"
    keys = {k.lower(): v for k, v in position.items()}
    values = {k: caseio.as_float(v) for k, v in keys.items() if caseio.as_float(v) is not None}
    unit = "px"
    if any("mm" in k for k in values):
        unit = "mm"
    elif any("px" in k for k in values):
        unit = "px"
    elif values and max(abs(v) for v in values.values()) <= max(canvas["width_mm"],
                                                                canvas["height_mm"]):
        unit = "mm"                           # small numbers are physical sizes
    def pick(names, default):
        for name in names:
            for key in values:
                if name in key:
                    return values[key]
        return default
    x = pick(["x", "left"], 0.0)
    y = pick(["y", "top"], 0.0)
    w = pick(["w", "width"], canvas.get("width_mm") or 174.0)
    h = pick(["h", "height"], 12.0)
    if unit == "mm":
        x, y, w, h = (units.to_inches(v, "mm") for v in (x, y, w, h))
        x, y, w, h = (v * canvas["dpi"] for v in (x, y, w, h))
    return {"x": x, "y": y, "w": w, "h": h}, "case position (%s)" % unit


def _plan_one(record, canvas, layout_rules, font):
    ladder = [float(v) for v in layout_rules.get("size_ladder_pt") or [9, 8, 7, 6]]
    line_height = float(layout_rules.get("line_height") or 1.28)
    max_lines_default = int(layout_rules.get("max_lines_default") or 2)
    max_lines_hard = int(layout_rules.get("max_lines_hard") or 3)
    margin = 2.0 * canvas["dpi"] / 25.4
    default_box = {"x": margin, "y": margin,
                   "w": canvas["width_px"] - 2 * margin,
                   "h": float(max_lines_hard) * max(ladder) * canvas["dpi"] / 72.0 * line_height}
    box, box_source = _box_from_position(record.get("position"), canvas, default_box)
    paragraphs = label_text(record, layout_rules)
    protect = list(layout_rules.get("protect_examples") or []) + list(record.get("keep_together") or [])
    requested_lines = record.get("max_lines")
    budget = int(requested_lines) if requested_lines else (
        max_lines_default * max(1, len(paragraphs) // 2) if len(paragraphs) > 1 else max_lines_default)
    budget = max(1, min(budget, max_lines_hard * max(1, len(paragraphs))))

    def attempt(size_pt):
        size_px = size_pt * canvas["dpi"] / 72.0
        lines, ok_all, widest = [], True, 0.0
        for para in paragraphs:
            para_lines, ok = textmetrics.wrap_text(
                para, box["w"], size_px, max_lines=None, font_path=font, protect=protect)
            lines.extend(para_lines)
            ok_all = ok_all and ok
            widest = max(widest, max([textmetrics.measure(line, size_px, font)
                                      for line in para_lines] or [0]))
        height = size_px * line_height * len(lines)
        return {
            "size_px": size_px, "lines": lines, "width_px": widest,
            "height_px": height,
            "fits": ok_all and len(lines) <= budget and widest <= box["w"] + 0.5
                    and height <= box["h"] + 0.5,
        }

    chosen = None
    for size_pt in sorted(ladder, reverse=True):
        trial = attempt(size_pt)
        trial["size_pt"] = size_pt
        if trial["fits"]:
            chosen = trial
            break
    if chosen is None:
        size_pt = min(ladder)
        chosen = attempt(size_pt)
        chosen["size_pt"] = size_pt
        chosen["fits"] = False
    reasons = []
    if len(chosen["lines"]) > budget:
        reasons.append("needs %d lines but budget is %d" % (len(chosen["lines"]), budget))
    if chosen["width_px"] > box["w"] + 0.5:
        reasons.append("text is %.1f px wide, slot is %.1f px" % (chosen["width_px"], box["w"]))
    if chosen["height_px"] > box["h"] + 0.5:
        reasons.append("block is %.1f px tall, slot is %.1f px" % (chosen["height_px"], box["h"]))
    actions = []
    if not chosen["fits"]:
        actions = ["widen the slot by %.0f%%" % max(0.0, (chosen["width_px"] / max(1e-6, box["w"]) - 1) * 100),
                   "allow %d more line(s)" % max(0, len(chosen["lines"]) - budget),
                   "move this label to a callout with a leader line",
                   "use the shorter approved wording (never drop a qualifier)"]
    bbox = textmetrics.lines_bbox(chosen["lines"], chosen["size_px"], box["x"], box["y"],
                                  anchor="start", line_height=line_height)
    return {
        "id": record.get("id"),
        "object": record.get("object"),
        "paragraphs": paragraphs,
        "language_mode": record.get("language_mode"),
        "box": {k: round(v, 2) for k, v in box.items()},
        "box_source": box_source,
        "line_budget": budget,
        "size_pt": chosen["size_pt"],
        "size_px": round(chosen["size_px"], 2),
        "lines": chosen["lines"],
        "line_boxes": bbox,
        "text_width_px": round(chosen["width_px"], 2),
        "text_height_px": round(chosen["height_px"], 2),
        "fits": bool(chosen["fits"]),
        "reasons": reasons,
        "recommended_actions": actions,
    }


def plan_layout(required, canvas, layout_rules, font=None, graphics=None):
    checks, planned = [], []
    font = font or textmetrics.find_font()
    for record in required.get("labels") or []:
        entry = _plan_one(record, canvas, layout_rules, font)
        planned.append(entry)
        checks.append(diag.record(
            "%s.fit" % entry["id"], "fits the slot at >= %s pt"
            % min(layout_rules.get("size_ladder_pt") or [6]),
            {"lines": len(entry["lines"]), "size_pt": entry["size_pt"],
             "width_px": entry["text_width_px"]},
            entry["fits"], "; ".join(entry["reasons"]) or "wrapped and sized within budget"))

    overlaps = []
    for i, left in enumerate(planned):
        for right in planned[i + 1:]:
            hit = _overlap(_union(left["line_boxes"]), _union(right["line_boxes"]))
            if hit:
                overlaps.append([left["id"], right["id"], round(hit, 2)])
    checks.append(diag.record(
        "layout.text_overlap", "no label box overlaps another", overlaps or "none",
        not overlaps, "overlap area in px^2 between planned label blocks"))

    graphic_hits = []
    for box in graphics or []:
        for entry in planned:
            hit = _overlap(_union(entry["line_boxes"]), box)
            if hit:
                graphic_hits.append([entry["id"], round(hit, 2)])
    if graphics:
        checks.append(diag.record(
            "layout.graphic_overlap", "no label covers a graphic element",
            graphic_hits or "none", not graphic_hits,
            "graphic boxes were supplied by the case"))

    overflow = [e["id"] for e in planned
                if _union(e["line_boxes"])[2] > canvas["width_px"]
                or _union(e["line_boxes"])[3] > canvas["height_px"]]
    checks.append(diag.record("layout.canvas_overflow", "all labels inside the canvas",
                              overflow or "none", not overflow))

    report = diag.report(checks, meta={
        "schema": "figkit.layout-plan/1",
        "case_id": required.get("case_id"),
        "language_mode": required.get("language_mode"),
        "canvas": canvas,
        "font": font,
        "labels": planned,
    })
    return report


def _union(boxes):
    if not boxes:
        return (0, 0, 0, 0)
    return (min(b["x"] for b in boxes), min(b["y"] for b in boxes),
            max(b["x"] + b["w"] for b in boxes), max(b["y"] + b["h"] for b in boxes))


def _overlap(a, b):
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return 0.0
    return width * height


# ---------------------------------------------------------------- check-svg --
def parse_svg_texts(path):
    text = caseio.load_text(path)
    view = (0.0, 0.0, 0.0, 0.0)
    match = re.search(r'viewBox\s*=\s*"([\d.\-+ ]+)"', text)
    if match:
        parts = [float(v) for v in match.group(1).split()]
        if len(parts) == 4:
            view = tuple(parts)
    nodes = []
    for match in re.finditer(r"<text\b([^>]*)>(.*?)</text>", text, re.S):
        attrs, inner = match.group(1), match.group(2)
        content = re.sub(r"<[^>]+>", "", inner)
        content = (content.replace("&amp;", "&").replace("&lt;", "<")
                   .replace("&gt;", ">").replace("&#x27;", "'").replace("&quot;", '"'))
        content = content.strip()
        if not content:
            continue
        size_match = re.search(r'font-size\s*[:=]\s*["\']?([\d.]+)', attrs)
        size = float(size_match.group(1)) if size_match else 10.0
        x = _attr_float(attrs, "x")
        y = _attr_float(attrs, "y")
        translate = re.search(
            r'transform\s*=\s*"translate\(\s*([-\d.]+)[ ,]+([-\d.]+)\s*\)', attrs)
        if translate:
            x += float(translate.group(1))
            y += float(translate.group(2))
        nodes.append({"text": content, "size_px": size, "x": x, "y": y})
    return view, nodes


def _attr_float(attrs, name):
    match = re.search(r'\b%s\s*=\s*"([-\d.]+)"' % name, attrs)
    if match:
        try:
            return float(match.group(1))
        except ValueError:
            return 0.0
    return 0.0


def check_svg(plan, svg_path):
    view, nodes = parse_svg_texts(svg_path)
    checks = []
    checks.append(diag.record("svg.text_nodes", ">=1", len(nodes), len(nodes) > 0,
                              "text elements parsed from %s" % os.path.basename(svg_path)))
    document = "\n".join(node["text"] for node in nodes)
    missing = []
    for entry in plan.get("labels") or []:
        for line in entry.get("lines") or []:
            if line.strip() and line.strip() not in document:
                missing.append({"label": entry.get("id"), "line": line.strip()})
    checks.append(diag.record("svg.lines_present", "every planned line appears",
                              missing or "all present", not missing,
                              "wrapped lines must be the lines actually drawn"))

    width = view[2] if view[2] else None
    height = view[3] if view[3] else None
    outside = []
    boxes = []
    for node in nodes:
        node_width = textmetrics.measure(node["text"], node["size_px"])
        box = (node["x"], node["y"] - node["size_px"], node["x"] + node_width, node["y"])
        boxes.append({"text": node["text"], "box": box})
        if width and height and (box[0] < -0.5 or box[1] < -node["size_px"] * 1.2
                                 or box[2] > width + 0.5 or box[3] > height + 0.5):
            outside.append(node["text"][:24])
    checks.append(diag.record("svg.inside_canvas", "inside the viewBox",
                              outside or "all inside", not outside,
                              "text bounding boxes measured with font metrics"))

    overlaps = []
    for i, left in enumerate(boxes):
        for right in boxes[i + 1:]:
            if _overlap(left["box"], right["box"]) > 0.25 * min(
                    (left["box"][2] - left["box"][0]) * (left["box"][3] - left["box"][1]),
                    (right["box"][2] - right["box"][0]) * (right["box"][3] - right["box"][1])):
                overlaps.append([left["text"][:16], right["text"][:16]])
    checks.append(diag.record("svg.text_overlap", "text nodes do not overlap",
                              overlaps or "none", not overlaps,
                              "measured from the SVG text coordinates"))

    sizes = sorted({round(node["size_px"], 2) for node in nodes})
    checks.append(diag.record("svg.font_sizes", "consistent with the plan",
                              sizes, len(sizes) <= 6,
                              "distinct font-size values in SVG user units (points for "
                              "a point-based viewBox); the plan used a bounded ladder"))
    report = diag.report(checks, meta={
        "schema": "figkit.layout-svg-check/1",
        "svg": os.path.abspath(svg_path),
        "viewBox": list(view),
        "text_nodes": len(nodes),
        "case_id": plan.get("case_id"),
    })
    return report


# --------------------------------------------------------------------- CLI ---
def cmd_plan(args):
    rules = caseio.load_json(args.rules or DEFAULT_RULES)
    layout_rules = (rules or {}).get("layout") or {}
    canvas = parse_canvas(args.canvas, args.dpi, args.width_mm, args.height_mm)
    required = caseio.load_json(args.labels)
    if not isinstance(required, dict) or not required.get("labels"):
        sys.stderr.write("[label_audit] label table is empty: %s\n" % args.labels)
        return 2
    graphics = []
    if args.graphics:
        data = caseio.load_json(args.graphics)
        for item in caseio.as_list(data):
            if isinstance(item, dict) and isinstance(item.get("box"), (list, tuple)):
                box = [float(v) for v in item["box"]]
                if len(box) == 4:
                    graphics.append(tuple(box))
    report = plan_layout(required, canvas, layout_rules, font=args.font, graphics=graphics)
    caseio.write_json(args.out, report)
    if not args.quiet:
        for entry in report["labels"]:
            state = "FIT " if entry["fits"] else "FAIL"
            print("%s %-6s %-5s pt  lines=%d  %s" % (
                state, entry["id"], entry["size_pt"], len(entry["lines"]),
                " | ".join(entry["lines"])))
            for reason in entry["reasons"]:
                print("        reason: %s" % reason)
            for action in entry["recommended_actions"][:2]:
                print("        action: %s" % action)
        print("[layout_plan] wrote %s  all_pass=%s (%d/%d)"
              % (args.out, report["all_pass"], report["summary"]["passed"],
                 report["summary"]["total"]))
    if args.strict:
        return 0 if report["all_pass"] else 1
    return 0


def cmd_check_svg(args):
    plan = caseio.load_json(args.plan)
    if not isinstance(plan, dict) or not plan.get("labels"):
        sys.stderr.write("[layout_plan] plan is empty: %s\n" % args.plan)
        return 2
    if not os.path.isfile(args.svg):
        sys.stderr.write("[layout_plan] svg not found: %s\n" % args.svg)
        return 2
    report = check_svg(plan, args.svg)
    caseio.write_json(args.out, report)
    if not args.quiet:
        print(diag.format_table(report["checks"]))
        print("[layout_plan] wrote %s  all_pass=%s" % (args.out, report["all_pass"]))
    if args.strict:
        return 0 if report["all_pass"] else 1
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Plan and verify bilingual label layout.")
    sub = parser.add_subparsers(dest="command")

    p_plan = sub.add_parser("plan", help="labels_required.json -> layout_plan.json")
    p_plan.add_argument("--labels", required=True)
    p_plan.add_argument("--canvas", default="174x130mm")
    p_plan.add_argument("--dpi", type=int, default=300)
    p_plan.add_argument("--width-mm", type=float, default=None)
    p_plan.add_argument("--height-mm", type=float, default=None)
    p_plan.add_argument("--rules", default=None)
    p_plan.add_argument("--font", default=None)
    p_plan.add_argument("--graphics", default=None,
                        help="json list of {box: [x0,y0,x1,y1]} graphic elements")
    p_plan.add_argument("--out", default="layout_plan.json")
    p_plan.add_argument("--strict", action="store_true")
    p_plan.add_argument("--quiet", action="store_true")
    p_plan.set_defaults(func=cmd_plan)

    p_svg = sub.add_parser("check-svg", help="plan vs produced SVG")
    p_svg.add_argument("--plan", required=True)
    p_svg.add_argument("--svg", required=True)
    p_svg.add_argument("--out", default="layout_svg_check.json")
    p_svg.add_argument("--strict", action="store_true")
    p_svg.add_argument("--quiet", action="store_true")
    p_svg.set_defaults(func=cmd_check_svg)

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
