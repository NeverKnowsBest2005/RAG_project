"""把 docs/member3/成员三-实验报告.md 生成排版后的 DOCX（成员三报告分册）。

依赖 python-docx。正文、表格、代码块、图片都从 Markdown 读取，数字来自最终证据文件。
"""

from __future__ import annotations

import re
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
REPORT_MD = ROOT / "docs" / "member3" / "成员三-实验报告.md"
OUT = ROOT / "docs" / "member3" / "成员三-实验报告.docx"


def set_run_font(run, *, name: str = "宋体", size: float = 10.5, bold: bool | None = None,
                 color: RGBColor | None = None, italic: bool | None = None, east: str | None = None):
    run.font.name = name
    run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if italic is not None:
        run.italic = italic
    if color is not None:
        run.font.color.rgb = color
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.rFonts
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), east or name)
    return run


def set_style_font(style, name: str, size: float, *, bold: bool | None = None, color: RGBColor | None = None):
    style.font.name = name
    style.font.size = Pt(size)
    if bold is not None:
        style.font.bold = bold
    if color is not None:
        style.font.color.rgb = color
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.rFonts
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), name)


def add_inline(paragraph, text: str, *, size: float = 10.5, base_color: RGBColor | None = None):
    """处理 **bold** 和 `inline code`，其余按普通正文。"""
    # 先分粗体，再在每个粗体片段内部分行内代码——这样
    # “**不能拿 `HttpClient.get_version()` 当包版本**”这种嵌套写法不会把
    # 反引号当作普通文字留在 DOCX 里。
    for strong in re.split(r"(\*\*.*?\*\*)", text):
        if not strong:
            continue
        is_bold = strong.startswith("**") and strong.endswith("**")
        inner = strong[2:-2] if is_bold else strong
        for token in re.split(r"(`[^`]+`)", inner):
            if not token:
                continue
            if token.startswith("`") and token.endswith("`"):
                run = paragraph.add_run(token[1:-1])
                set_run_font(
                    run, name="Menlo", size=size - 1.2,
                    color=RGBColor(0xA3, 0x25, 0x25), east="宋体", bold=is_bold,
                )
            else:
                run = paragraph.add_run(token)
                set_run_font(run, size=size, bold=is_bold, color=base_color)
    return paragraph


def shade_paragraph(paragraph, fill: str):
    ppr = paragraph._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    ppr.append(shd)


def shade_cell(cell, fill: str):
    tcpr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tcpr.append(shd)


def add_page_number(paragraph):
    run = paragraph.add_run()
    fld_char1 = OxmlElement("w:fldChar")
    fld_char1.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = " PAGE "
    fld_char2 = OxmlElement("w:fldChar")
    fld_char2.set(qn("w:fldCharType"), "end")
    run._r.append(fld_char1)
    run._r.append(instr)
    run._r.append(fld_char2)
    set_run_font(run, size=9, color=RGBColor(0x66, 0x66, 0x66))


def add_cover(doc: Document):
    # 第一页与之前提交的实验四报告保持同一套信息栏：
    # 课程名称 / 实验名称 / 学院 / 专业 / 指导教师 / 报告人 / 学号 / 实验时间 / 提交时间。
    # 除“报告人—学号”一行有 4 列外，其余取值跨 3 列；标题、教务处制和页面比例参照模板。
    for _ in range(4):
        doc.add_paragraph()
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("深 圳 大 学 实 验 报 告")
    set_run_font(r, name="宋体", size=22, bold=True, color=RGBColor(0x33, 0x33, 0x33))

    for _ in range(3):
        doc.add_paragraph()

    table = doc.add_table(rows=8, cols=4)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    widths = [0.98, 1.47, 0.63, 1.57]
    for idx, width in enumerate(widths):
        table.columns[idx].width = Inches(width)
        for cell in table.columns[idx].cells:
            cell.width = Inches(width)

    seven_rows = [
        ("课程名称", "岗位实践"),
        ("实验名称", "实验四：基础容器化与 Agent 扩展"),
        ("学院", "计算机与软件学院"),
        ("专业", "软件工程（软工 02 班）"),
        ("指导教师", "黄耀东"),
    ]

    def fill_label(cell, text):
        cell.paragraphs[0].text = ""
        p0 = cell.paragraphs[0]
        p0.alignment = WD_ALIGN_PARAGRAPH.DISTRIBUTE
        p0.paragraph_format.space_after = Pt(0)
        set_run_font(p0.add_run(text), name="宋体", size=12)

    def fill_value(cell, text, *, size: float = 12):
        cell.paragraphs[0].text = ""
        p1 = cell.paragraphs[0]
        p1.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p1.paragraph_format.space_after = Pt(0)
        set_run_font(p1.add_run(text), name="宋体", size=size)

    for i, (key, value) in enumerate(seven_rows):
        row = table.rows[i]
        row.height = Inches(0.55)
        fill_label(row.cells[0], key)
        merged = row.cells[1].merge(row.cells[2]).merge(row.cells[3])
        fill_value(merged, value)

    # 报告人 / 学号 同一行。
    row = table.rows[5]
    row.height = Inches(0.55)
    fill_label(row.cells[0], "报告人")
    fill_value(row.cells[1], "穆巴来克")
    fill_label(row.cells[2], "学号")
    fill_value(row.cells[3], "2024150228")

    # 实验时间 / 提交时间。
    row = table.rows[6]
    row.height = Inches(0.55)
    fill_label(row.cells[0], "实验时间")
    fill_value(row.cells[1].merge(row.cells[2]).merge(row.cells[3]), "2026年12月18日星期五")
    row = table.rows[7]
    row.height = Inches(0.55)
    fill_label(row.cells[0], "提交时间")
    fill_value(row.cells[1].merge(row.cells[2]).merge(row.cells[3]), "2026年12月18日星期五")

    for _ in range(4):
        doc.add_paragraph()
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("教务处制")
    set_run_font(r, name="宋体", size=11)
    doc.add_page_break()


def setup_document(doc: Document):
    section = doc.sections[0]
    section.page_width = Inches(8.26875)
    section.page_height = Inches(11.69444)
    section.top_margin = Inches(0.8)
    section.bottom_margin = Inches(0.75)
    section.left_margin = Inches(0.8)
    section.right_margin = Inches(0.8)
    # 封面（第一页）沿用模板：不放页眉页脚；正文页才显示页脚页码。
    section.different_first_page_header_footer = True
    set_style_font(doc.styles["Normal"], "宋体", 10.5)
    doc.styles["Normal"].paragraph_format.line_spacing = 1.35
    doc.styles["Normal"].paragraph_format.space_after = Pt(4)
    for style_name, size, color in (
        ("Heading 1", 16, RGBColor(0x33, 0x33, 0x33)),
        ("Heading 2", 13.5, RGBColor(0x4B, 0x4B, 0x4B)),
        ("Heading 3", 11.5, RGBColor(0x4B, 0x4B, 0x4B)),
    ):
        st = doc.styles[style_name]
        set_style_font(st, "微软雅黑", size, bold=True, color=color)
        st.paragraph_format.space_before = Pt(10)
        st.paragraph_format.space_after = Pt(5)

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = footer.add_run("深圳大学实验报告 · 岗位实践 · 实验四（成员三分册）　　")
    set_run_font(r, size=9, color=RGBColor(0x66, 0x66, 0x66))
    add_page_number(footer)


def add_table(doc: Document, rows: list[list[str]]):
    if not rows:
        return
    cols = max(len(row) for row in rows)
    table = doc.add_table(rows=len(rows), cols=cols)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for r_idx, row in enumerate(rows):
        for c_idx in range(cols):
            cell = table.cell(r_idx, c_idx)
            cell.text = ""
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            text = row[c_idx] if c_idx < len(row) else ""
            add_inline(p, text.replace("<br>", " "), size=9.0)
            if r_idx == 0:
                shade_cell(cell, "E5E7EB")
                for run in p.runs:
                    run.bold = True
    doc.add_paragraph()


def add_code_block(doc: Document, lines: list[str]):
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Inches(0.25)
    p.paragraph_format.space_before = Pt(3)
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.line_spacing = 1.0
    shade_paragraph(p, "F1F5F9")
    for i, line in enumerate(lines):
        if i:
            p.add_run().add_break()
        run = p.add_run(line)
        set_run_font(run, name="Menlo", size=8.5, color=RGBColor(0x33, 0x33, 0x33), east="宋体")
    return p


def add_image(doc: Document, alt: str, path: Path):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(6)
    p.paragraph_format.space_after = Pt(2)
    run = p.add_run()
    run.add_picture(str(path), width=Inches(6.6))
    cap = doc.add_paragraph()
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    cap.paragraph_format.space_after = Pt(10)
    set_run_font(cap.add_run(alt), name="宋体", size=9.5, color=RGBColor(0x55, 0x55, 0x55))


def parse_and_add(doc: Document, md: str):
    lines = md.splitlines()
    i = 0
    in_code = False
    code_lines: list[str] = []
    table_lines: list[str] = []

    def flush_table():
        nonlocal table_lines
        if not table_lines:
            return
        clean = []
        for line in table_lines:
            if re.match(r"^\s*\|?\s*:?-{2,}", line):
                continue
            clean.append([c.strip() for c in line.strip().strip("|").split("|")])
        add_table(doc, clean)
        table_lines = []

    while i < len(lines):
        line = lines[i].rstrip()
        if line.strip().startswith("```"):
            if in_code:
                add_code_block(doc, code_lines)
                code_lines = []
                in_code = False
            else:
                flush_table()
                in_code = True
            i += 1
            continue
        if in_code:
            code_lines.append(line)
            i += 1
            continue
        if line.strip().startswith("|") and line.count("|") >= 2:
            table_lines.append(line)
            i += 1
            continue
        flush_table()

        img = re.match(r"^\s*!\[(.*?)\]\((.*?)\)\s*$", line)
        if img:
            alt, rel = img.group(1), img.group(2)
            image_path = (REPORT_MD.parent / rel).resolve()
            if image_path.exists():
                add_image(doc, alt, image_path)
            else:
                doc.add_paragraph(f"[缺图：{rel}]")
            i += 1
            continue
        if line.startswith("## "):
            doc.add_heading(line[3:].strip(), level=1)
        elif line.startswith("### "):
            doc.add_heading(line[4:].strip(), level=2)
        elif line.startswith("# "):
            # 标题已放在封面，跳过 markdown 一级标题
            pass
        elif line.strip() == "---":
            pass
        elif line.startswith("> "):
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Inches(0.25)
            add_inline(p, line[2:], size=9.5, base_color=RGBColor(0x55, 0x55, 0x55))
        elif re.match(r"^\s*[-*] ", line):
            p = doc.add_paragraph(style="List Bullet")
            add_inline(p, re.sub(r"^\s*[-*] ", "", line))
        elif re.match(r"^\s*\d+\. ", line):
            # 不用 Word 的 List Number 自动编号：它会跨章节全局连续（实验报告里
            # 变成 9. 10. 11.…）。直接保留 Markdown 原编号并按悬挂缩进排版。
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Inches(0.28)
            p.paragraph_format.first_line_indent = Inches(-0.22)
            add_inline(p, line.strip())
        elif line.strip():
            p = doc.add_paragraph()
            add_inline(p, line.strip())
        i += 1
    flush_table()


def main() -> int:
    md = REPORT_MD.read_text(encoding="utf-8")
    start = md.find("## 一、")
    body = md[start:] if start >= 0 else md
    doc = Document()
    setup_document(doc)
    add_cover(doc)

    # 正文标题
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_run_font(p.add_run("成员三工作报告"), name="黑体", size=20, bold=True,
                 color=RGBColor(0x33, 0x33, 0x33))
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_run_font(p.add_run("检索服务拆分与 Chroma Server 化"), name="微软雅黑", size=13,
                 color=RGBColor(0x55, 0x55, 0x55))
    doc.add_paragraph()

    parse_and_add(doc, body)
    doc.save(OUT)
    print("saved", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
