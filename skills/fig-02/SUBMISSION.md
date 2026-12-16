# SUBMISSION — scientific-figure-label-audit（科研绘图·文字修正与中英双语排版）

## 好任务

科研图里的文字标签是"最容易被改坏"的部分：拼写错、科学符号漏掉、单位写法不规范；短标签换长标签或做中英双语版时，又容易拥挤、遮挡图形、字号失衡。本题要做的不是"把文字写对"这一句提示词，而是把**文字准确、语言版本、排版可读、非目标图形不变**做成可逐项核对的流程。

本 Skill 面向的场景是：平台给原图 + 目标标签位置/对象 + 权威替换文字（或已确认的中英对照表）+ 字体要求，要求产出更新后的图（对应要求的语言版本）与标签核对结果。它明确**不做**：自行决定术语翻译、为省空间擅自删科学限定语、以及"因为题目用中文问就把要求保持英文的图改成中文"。

值得做的原因在于评分点的可判定性：文字/数字/符号是否准确、语言版本是否符合要求、排版是否清楚易读、不该改的图形是否原样保留。把单位错写 `µM`→`M`（差三个数量级）当作"错别字"放过，正是通用方案的常见失败；本题把它当作 `unit_wrong` 这种硬错误抓出来。

## 好作品

### 怎么用

```bash
# 1) 从 case 提取权威标签表（含中英变体、目标语言、位置、行数上限）
python3 -B label_audit.py extract --case /input/case.json --out /app/work/labels_required.json

# 2) 先用字体度量规划换行/字号/包围盒，再生成
python3 -B layout_plan.py plan --labels /app/work/labels_required.json \
        --canvas 174x130mm --dpi 300 --out /app/work/layout_plan.json --strict

# 3) 生成后核对文字（规范化后比较）
python3 -B label_audit.py check --labels /app/work/labels_required.json \
        --actual /app/output/figure.svg --out /app/output/label_audit.json --strict

# 4) 核对排版（逐行在 viewBox 内、无重叠）
python3 -B layout_plan.py check-svg --plan /app/work/layout_plan.json \
        --svg /app/output/figure.svg --out /app/output/layout_svg_check.json --strict
```

### 脚本与资源分工

| 文件 | 职责 |
|---|---|
| `label_audit.py` | `extract` 从 case 生成权威标签表；`check` 从产物 SVG/JSON/TXT 提取文字并逐标签比对；`normalise` 单独打印规范化形式 |
| `layout_plan.py` | `plan` 用字体度量做折行/字号/包围盒规划；`check-svg` 回读 SVG 文本坐标，查行在不在、出不出画布、重不重叠 |
| `label_rules.json` | 全部规则数据化：NFKC 规范化、单位别名表、科学限定语词表、语言模式、字号阶梯与行数上限 |
| `figkit/textmetrics.py` | 逐字符字宽、贪心折行、bbox 计算 |
| `figkit/{caseio,diag,units,inspect_file,palette}.py` | 容错 JSON、统一检查记录、单位解析、文件测量、颜色工具 |

### 关键判断规则

- **规范化后再比**：`37°C`/`37 ℃`/`37 C`、`10uM`/`10 µM`、上标 `⁻³`/`^-3` 都先归一，避免把"格式差异"误报为"文字错误"，也避免放过真错字。
- **单位按 (value, unit) 对比较**：`1.8 µM` vs `1.8 M` 判 `unit_wrong`（差 1000 倍），不是风格问题。
- **科学限定语不许丢**：`相对/±/n=/SEM/过表达/对照/approx/…` 在要求文本里有而产物没有，判 `qualifier_dropped`。
- **语言版本是硬约束**：中文题问也不得把英文图改成中文；双语必须有中英两种脚本。
- **排版先规划后回读**：字号阶梯 9→6 pt、默认 2 行/最多 3 行，度量真实文字宽度与高度，放不下给可执行建议而不是把字压到看不见。

## 好效果

以下均为本机真跑（Python 3.13.6，`-B` 运行），样例在 `selftest/`。

### 正向样例（正确双语图，全过）

`label_audit_ok.json`：**23/23 全过**。5 个标签（x/y 轴、图例、温度注、柱标签）中英双语变体齐全；`µM`/`°C` 单位对、限定语无缺失、语言模式 mixed 正确。`layout_svg_ok.json` 同步通过（计划行都出现在 SVG、在 viewBox 内、无文本重叠）。

### 反向样例（故意注入 5 类错误，全部被抓）

`label_audit_bad.json`：**15/23，8 项 fail**，对应注入的错误：

| 注入错误 | 被哪条检查抓出 |
|---|---|
| `Time(min)` 丢了中文变体 | `L1.text` fail |
| `水通透性 (u m/s)` 拼写错 | `L2.text` fail |
| `AQP4 over-expression` 且丢"过表达" | `L3.text` + `L3.qualifiers` fail |
| `37 C` 丢温度符号 | `L4.text` + `L4.units` fail |
| `1.8 M` 把 µM 写成 M | `L5.text` + `L5.units`（`unit_wrong`，expected µm / measured M）fail |

### 没做的事（如实说明）

- **没有真实调用生图模型**：本机样例 SVG/PNG 是 `make_label_fig.py` 手工构造的"正确/错误"两组，用于验证"提取→规划→核对"这条确定性链路；正式评测里的生图在平台环境执行。
- **未在官方三个固定案例上运行**：只验证了上述自建样例。
- **"图形未变"是规则级保证**：Skill 只允许改目标标签、不碰非文字元素；没有做像素级 diff（原图与结果图场景不同，无法公平做整图差异）。
