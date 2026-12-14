# -*- coding: utf-8 -*-
"""把论文 Markdown 转成符合毕业论文排版习惯的 Word。

格式约定（与多数高校毕设模板一致，可按学校要求再调）：
    章标题   黑体 三号(16pt) 居中，段前 12 磅、段后 12 磅
    二级标题 黑体 四号(14pt) 左对齐，段前 6 磅、段后 6 磅
    三级标题 黑体 小四(12pt) 左对齐
    正文     宋体 小四(12pt)，1.5 倍行距，首行缩进 2 字符
    表题     黑体 五号(10.5pt) 居中，位于表格上方
    表格     宋体 五号，三线表，表头加粗
    引用块   宋体 小四，左右各缩进 2 字符，单倍行距

用法：
    python tools/build_thesis_docx.py 输入.md 输出.docx
"""
from __future__ import annotations

import re
import sys

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor


def set_run(run, cn="宋体", en="Times New Roman", size=12, bold=False, color=None):
    run.font.name = en
    run.font.size = Pt(size)
    run.bold = bold
    if color is not None:
        run.font.color.rgb = color
    rpr = run._element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.append(fonts)
    fonts.set(qn("w:eastAsia"), cn)
    fonts.set(qn("w:ascii"), en)
    fonts.set(qn("w:hAnsi"), en)


def add_rich_text(paragraph, text, cn="宋体", size=12):
    """处理 **加粗** 与 `行内代码`。"""
    for seg in re.split(r"(\*\*[^*]+\*\*|`[^`]+`)", text):
        if not seg:
            continue
        if seg.startswith("**") and seg.endswith("**"):
            r = paragraph.add_run(seg[2:-2])
            set_run(r, cn=cn, size=size, bold=True)
        elif seg.startswith("`") and seg.endswith("`"):
            r = paragraph.add_run(seg[1:-1])
            set_run(r, cn=cn, en="Consolas", size=size - 1)
        else:
            r = paragraph.add_run(seg)
            set_run(r, cn=cn, size=size)


def add_heading(doc, text, level):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.line_spacing = 1.5
    if level == 1:
        pf.alignment = WD_ALIGN_PARAGRAPH.CENTER
        pf.space_before = Pt(12)
        pf.space_after = Pt(12)
        # 每章另起一页：论文正文的常规要求，首页除外
        if len(doc.paragraphs) > 1:
            pf.page_break_before = True
        r = p.add_run(text)
        set_run(r, cn="黑体", size=16, bold=True, color=RGBColor(0, 0, 0))
    elif level == 2:
        pf.space_before = Pt(10)
        pf.space_after = Pt(6)
        r = p.add_run(text)
        set_run(r, cn="黑体", size=14, bold=True, color=RGBColor(0, 0, 0))
    else:
        pf.space_before = Pt(6)
        pf.space_after = Pt(3)
        r = p.add_run(text)
        set_run(r, cn="黑体", size=12, bold=True)
    p.style = doc.styles["Heading %d" % min(level, 3)]
    # style 会覆盖字体，重新设一遍
    for r in p.runs:
        size = 16 if level == 1 else (14 if level == 2 else 12)
        set_run(r, cn="黑体", size=size, bold=True, color=RGBColor(0, 0, 0))
    return p


def add_body(doc, text, indent=True, space_after=0, space_before=0):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.line_spacing = 1.5
    pf.space_before = Pt(space_before)
    pf.space_after = Pt(space_after)
    if indent:
        pf.first_line_indent = Pt(24)  # 小四 12pt × 2 字符
    add_rich_text(p, text)
    return p


def add_quote(doc, text):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.line_spacing = 1.0
    pf.left_indent = Pt(24)
    pf.right_indent = Pt(24)
    pf.space_before = Pt(3)
    pf.space_after = Pt(3)
    add_rich_text(p, text)
    return p


def add_list_item(doc, text, ordered, number=None):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.line_spacing = 1.5
    pf.left_indent = Pt(24)
    pf.first_line_indent = Pt(0)
    pf.space_before = Pt(0)
    pf.space_after = Pt(0)
    prefix = f"{number}. " if ordered else "• "
    r = p.add_run(prefix)
    set_run(r, size=12)
    add_rich_text(p, text)
    return p


def add_reference(doc, text):
    """参考文献条目：悬挂缩进（编号顶格，续行缩进 2 字符），行距单倍。"""
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    pf.left_indent = Pt(24)
    pf.first_line_indent = Pt(-24)
    pf.space_before = Pt(0)
    pf.space_after = Pt(3)
    pf.line_spacing = 1.15
    add_rich_text(p, text)
    return p


def add_caption(doc, text):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.alignment = WD_ALIGN_PARAGRAPH.CENTER
    pf.space_before = Pt(6)
    pf.space_after = Pt(3)
    pf.line_spacing = 1.0
    r = p.add_run(text)
    set_run(r, cn="黑体", size=10.5, bold=False)
    # 表题与表格必须同页：否则 Word 会把表题留在页底、表格甩到下一页
    pf.keep_with_next = True
    return p


def _border(el_tag, val="single", sz="8"):
    el = OxmlElement(f"w:{el_tag}")
    el.set(qn("w:val"), val)
    el.set(qn("w:sz"), sz)
    el.set(qn("w:space"), "0")
    el.set(qn("w:color"), "000000")
    return el


def style_three_line(table):
    tbl_pr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    borders.append(_border("top", sz="12"))
    borders.append(_border("bottom", sz="12"))
    for edge in ("left", "right", "insideH", "insideV"):
        borders.append(_border(edge, val="none", sz="0"))
    tbl_pr.append(borders)

    # 表头行下框线
    for cell in table.rows[0].cells:
        tc_pr = cell._tc.get_or_add_tcPr()
        tc_borders = OxmlElement("w:tcBorders")
        tc_borders.append(_border("bottom", sz="8"))
        tc_pr.append(tc_borders)


def add_table(doc, rows, usable_cm=15.4):
    if not rows:
        return
    ncol = len(rows[0])
    table = doc.add_table(rows=len(rows), cols=ncol)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False

    # 按每列最长内容分配列宽，避免"短标签列占满半页、长说明列被挤成竖排"。
    # 中文按 2 个宽度计，否则 4 个汉字的标签列会被算得过窄，出现"操作系/统"这种断行。
    def visual_len(text):
        return sum(2 if ord(ch) > 127 else 1 for ch in text)

    weights = []
    for j in range(ncol):
        longest = max((visual_len(r[j]) if j < len(r) else 0) for r in rows)
        weights.append(min(max(longest, 8), 36))
    total_w = sum(weights)
    for j, w in enumerate(weights):
        width = Cm(usable_cm * w / total_w)
        for row in table.rows:
            row.cells[j].width = width

    # 收紧单元格左右内边距：默认 0.19cm 会把 4 字表头挤成两行
    tbl_pr = table._tbl.tblPr
    mar = OxmlElement("w:tblCellMar")
    for side, w in (("left", "45"), ("right", "45"), ("top", "20"), ("bottom", "20")):
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:w"), w)
        el.set(qn("w:type"), "dxa")
        mar.append(el)
    tbl_pr.append(mar)

    # 表头跨页重复
    tr_pr = table.rows[0]._tr.get_or_add_trPr()
    header = OxmlElement("w:tblHeader")
    header.set(qn("w:val"), "true")
    tr_pr.append(header)

    # 单行不跨页拆断：一行内容被拆到两页会让列对齐看起来错位
    for row in table.rows:
        row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
    for i, row in enumerate(rows):
        for j in range(ncol):
            cell = table.cell(i, j)
            cell.text = ""
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(1)
            p.paragraph_format.space_after = Pt(1)
            p.paragraph_format.line_spacing = 1.0
            text = row[j] if j < len(row) else ""
            # 长文本列左对齐，短内容居中：整列居中会让长句每行起止不齐，反而难读
            long_text = len(text) > 14
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT if (long_text or (i > 0 and j == 0)) else WD_ALIGN_PARAGRAPH.CENTER
            r = p.add_run(text)
            set_run(r, size=9.5 if i == 0 else 10, bold=(i == 0))
    style_three_line(table)


def parse_table_row(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def is_sep_row(line):
    return bool(re.match(r"^\|[\s:\-|]+\|$", line.strip()))


def add_page_number(section):
    """页脚居中插入 PAGE 域，Word 打开后自动显示当前页码。"""
    p = section.footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run()
    set_run(run, cn="宋体", size=10.5)
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = " PAGE "
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.append(fld_begin)
    run._r.append(instr)
    run._r.append(fld_end)


def build(md_paths, docx_path):
    lines = []
    for p in md_paths:
        lines.extend(open(p, encoding="utf-8").read().splitlines())
        lines.append("")

    doc = Document()
    sec = doc.sections[0]
    sec.page_height = Cm(29.7)
    sec.page_width = Cm(21.0)
    sec.top_margin = Cm(2.54)
    sec.bottom_margin = Cm(2.54)
    sec.left_margin = Cm(3.0)
    sec.right_margin = Cm(2.6)

    normal = doc.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(12)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")

    add_page_number(sec)

    i = 0
    last_was_table = False
    n = len(lines)
    while i < n:
        raw = lines[i]
        line = raw.rstrip()
        s = line.strip()

        if not s:
            i += 1
            continue

        # 表格
        if s.startswith("|"):
            block = []
            while i < n and lines[i].strip().startswith("|"):
                if not is_sep_row(lines[i]):
                    block.append(parse_table_row(lines[i]))
                i += 1
            add_table(doc, block)
            last_was_table = True
            continue

        # 标题
        m = re.match(r"^(#{1,3})\s+(.*)$", s)
        if m:
            add_heading(doc, m.group(2).strip(), len(m.group(1)))
            i += 1
            continue

        # 表题 / 图题
        if re.match(r"^表\s*\d+-\d+", s):
            add_caption(doc, s)
            i += 1
            continue

        # 引用
        if s.startswith(">"):
            add_quote(doc, s.lstrip("> ").strip())
            i += 1
            continue

        # 列表
        m = re.match(r"^(\d+)\.\s+(.*)$", s)
        if m:
            add_list_item(doc, m.group(2), True, m.group(1))
            i += 1
            continue
        if re.match(r"^[-*]\s+", s):
            add_list_item(doc, re.sub(r"^[-*]\s+", "", s), False)
            i += 1
            continue

        # 参考文献条目按悬挂缩进排版，正文缩进不适用
        if re.match(r"^\[\d+\]\s+", s):
            add_reference(doc, s)
            i += 1
            continue

        # 正文（合并硬换行的续行）；紧跟表格的段落补一点段前距，避免贴住表格底线
        add_body(doc, s, space_before=6 if last_was_table else 0)
        last_was_table = False
        i += 1

    doc.save(docx_path)
    print(f"已生成：{docx_path}")
    # 统计
    body_chars = sum(len(p.text) for p in doc.paragraphs)
    print(f"段落 {len(doc.paragraphs)}，表格 {len(doc.tables)}，正文字符约 {body_chars}")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("用法：python build_thesis_docx.py 输入1.md [输入2.md ...] 输出.docx")
        raise SystemExit(1)
    build(sys.argv[1:-1], sys.argv[-1])
