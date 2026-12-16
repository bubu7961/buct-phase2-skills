---
name: scientific-figure-label-audit
description: Correct and re-lay-out the text labels of a scientific figure from an authoritative Chinese/English table, then verify the produced labels byte-canonically: text accuracy, unit pairs, scientific qualifiers, the requested language version, and no overlap/overflow/edge clipping, while the non-text graphics and relationships stay unchanged. Use when a case gives a figure plus correct or bilingual label texts and asks for corrected labels, not for translating terms itself or redrawing the data.
---

# scientific-figure-label-audit

The hard part of relabelling a scientific figure is not "write the text", it is proving the
new label says exactly the authoritative text, keeps every scientific qualifier and unit,
uses the requested language version, fits the slot without overlapping the data, and leaves
everything else untouched. This Skill splits that into a canonical **audit** and a
metric-driven **layout plan**, both checked against the produced file.

## 1. When to use / when not to use

Use when the case provides:

- a figure whose labels contain typos, missing symbols, non-standard units, or need a
  longer / bilingual rewrite,
- the authoritative texts (correct text, or a confirmed zh↔en table), the target language
  version (zh / en / bilingual), the label anchors/positions and font requirements.

Do **not** use for: deciding the translation yourself (the case gives the wording),
deleting scientific qualifiers to save space, or redrawing the data/graphics. The Skill
must never change the figure because the request happened to be written in Chinese: the
case's requested language version is a hard constraint.

## 2. Runtime contract

| item | value |
|---|---|
| entry scripts | `label_audit.py` (extract / check / normalise) and `layout_plan.py` (plan / check-svg) |
| rules | `label_rules.json` — canonicalisation, unit aliases, qualifiers, language, layout ladder (all data, not code) |
| interpreter | `python3`; standard library + optional `Pillow` (font metrics) |
| work dir | `/app/work` (labels_required.json, layout_plan.json) |
| deliverables | `/app/output/` — corrected figure(s) + label audit + `result.json` |

## 3. Procedure (follow in order)

### Step 1 — extract the authoritative label table
```bash
python3 -B label_audit.py extract --case /input/case.json --out /app/work/labels_required.json
```
One record per label: `id`, `object`, `original` (possibly wrong), the correct `zh`/`en`
texts, `language_mode`, optional `position`, `max_lines`, `keep_together`. This is the
**only** source of truth for wording; do not paraphrase or "improve" it.

### Step 2 — plan the layout before generating
```bash
python3 -B layout_plan.py plan --labels /app/work/labels_required.json \
        --canvas 174x130mm --dpi 300 --out /app/work/layout_plan.json --strict
```
`plan` measures the real text with font metrics, wraps it within the slot, picks the
largest size from the documented ladder that still fits, and reports an actionable failure
(widen the slot / allow more lines / use a callout / shorter approved wording) instead of
letting the image model shrink text to 3 pt or overlap the bars.

### Step 3 — produce the corrected figure
Call the image model with the planned lines, sizes and boxes. A bilingual label uses the
two approved variants (stacked or separated per `label_rules.json`); never drop the
Chinese or English half to save space.

### Step 4 — verify the produced labels
```bash
python3 -B label_audit.py check --labels /app/work/labels_required.json \
        --actual /app/output/figure.svg --out /app/output/label_audit.json --strict
```
`check` canonicalises both sides (Unicode NFKC, unit spelling, degree/superscripts,
spacing) and compares every label: text present, unit pairs as `(value, unit)`, scientific
qualifiers kept, language version correct, and no extra invented text.

### Step 5 — verify the layout of the produced SVG
```bash
python3 -B layout_plan.py check-svg --plan /app/work/layout_plan.json \
        --svg /app/output/figure.svg --out /app/output/layout_svg_check.json --strict
```
Checks that every planned line is really present, sits inside the viewBox, and does not
overlap another text node or a graphic box.

### Step 6 — assemble `result.json`
Use `result_builder.py --case /input/case.json --outputs /app/output --audit
label_audit.json` so contract fields map to real files. Never pre-write `result.json`.

## 4. Decision rules the code enforces

1. **Wording comes from the case.** `text_mismatch` fires when the canonical produced text
   differs from the required text (including a dropped zh/en half in bilingual mode).
2. **Units are compared as (value, unit) pairs.** `10uM`/`10 µM`/`10μm` canonicalise to one
   form; `1.8 µM` vs `1.8 M` is `unit_wrong`, a three-order-of-magnitude error, not a typo.
3. **Qualifiers are not optional.** `相对/±/n=/SEM/过表达/对照/approx/…` present in the
   required text but missing from the produced label is `qualifier_dropped`.
4. **Language version is a hard constraint.** An en-only case must not gain Han characters
   just because the request was in Chinese; a bilingual case must keep both scripts.
5. **Layout is planned, not eyeballed.** A documented size ladder (9 → 6 pt), a hard line
   budget (default 2, max 3) and font-metric wrapping decide the fit; `check-svg` re-measures
   the SVG's own text coordinates for overlap and canvas overflow.
6. **Non-text content is preserved.** The Skill never edits paths, colours, or data
   relationships; only target labels are replaced.

## 5. Failure handling

| situation | behaviour |
|---|---|
| no label table / no translations in case | `extract` warns and exits non-zero; do not invent labels |
| produced labels missing / empty | `document.readable` fails |
| required text absent | `text_mismatch` (or `missing_label`) fails with the missing variants |
| value right, unit wrong | `unit_wrong` fails and names expected vs measured |
| label does not fit | `layout_plan` fails `.fit` with reasons + recommended actions |
| SVG text overlaps or leaves the viewBox | `check-svg` fails `text_overlap` / `inside_canvas` |

## 6. Package layout

```
label_audit.py        extract the authoritative label table; check produced labels
layout_plan.py        plan wrapping/size/bbox; re-check the produced SVG
label_rules.json      canonicalisation, unit aliases, qualifiers, language, layout ladder
result_builder.py     assemble result.json from real files + output_contract
figkit/caseio.py      tolerant JSON, key aliasing, hashing, writing
figkit/textmetrics.py font-metric wrapping, measuring, box fitting
figkit/diag.py        uniform required/measured/pass records
figkit/units.py       length/dpi parsing (canvas geometry)
figkit/inspect_file.py byte-level file measurement (PNG/TIFF/SVG)
figkit/palette.py     colour helpers (shared with the series-style skill)
```

## 7. Limits

- The Skill does **not** translate terms or choose the wording; it applies the case's
  authoritative texts.
- The layout model uses font-metric wrapping, not a full rasteriser; it is deliberately
  conservative and reports its chosen size/fill so a human can re-check.
- It verifies label text and geometry; "the data curves are unchanged" is enforced by the
  rule "edit only target labels" and by not touching non-text elements, not by a
  pixel-difference test.
