#!/usr/bin/env python3
"""将 Markdown 报告转换为 Word docx 格式"""

from docx import Document
from docx.shared import Pt, Inches, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.style import WD_STYLE_TYPE
import re

def create_docx_from_md(md_file, docx_file):
    """读取 md 文件并转换为 docx"""
    doc = Document()

    # 设置默认字体
    style = doc.styles['Normal']
    font = style.font
    font.name = '宋体'
    font.size = Pt(12)

    # 读取 md 文件
    with open(md_file, 'r', encoding='utf-8') as f:
        lines = f.readlines()

    in_code_block = False
    code_content = []

    for line in lines:
        line = line.rstrip('\n')

        # 处理代码块
        if line.startswith('```'):
            if in_code_block:
                # 结束代码块
                p = doc.add_paragraph()
                p.style = doc.styles['Normal']
                run = p.add_run('\n'.join(code_content))
                run.font.name = 'Consolas'
                run.font.size = Pt(10)
                code_content = []
                in_code_block = False
            else:
                in_code_block = True
            continue

        if in_code_block:
            code_content.append(line)
            continue

        # 跳过空行
        if not line.strip():
            continue

        # 处理标题
        if line.startswith('#'):
            level = line.count('#')
            title = line.lstrip('#').strip()
            if level == 1:
                p = doc.add_heading(title, level=0)
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            elif level == 2:
                doc.add_heading(title, level=1)
            elif level == 3:
                doc.add_heading(title, level=2)
            elif level == 4:
                doc.add_heading(title, level=3)
            continue

        # 处理分隔线
        if line.startswith('---'):
            doc.add_page_break()
            continue

        # 处理表格
        if '|' in line and line.strip().startswith('|'):
            # 简单处理表格为文本
            cells = [c.strip() for c in line.split('|') if c.strip()]
            if cells and not all(c.startswith('-') for c in cells):
                p = doc.add_paragraph()
                run = p.add_run(' | '.join(cells))
                run.font.size = Pt(10)
            continue

        # 处理列表
        if line.strip().startswith('- ') or line.strip().startswith('* '):
            text = line.strip()[2:]
            p = doc.add_paragraph(text, style='List Bullet')
            continue

        if re.match(r'^\d+\.', line.strip()):
            text = re.sub(r'^\d+\.\s*', '', line.strip())
            p = doc.add_paragraph(text, style='List Number')
            continue

        # 处理粗体和斜体
        text = line.strip()
        p = doc.add_paragraph()

        # 简单处理：将 **text** 替换为粗体
        parts = re.split(r'(\*\*.*?\*\*)', text)
        for part in parts:
            if part.startswith('**') and part.endswith('**'):
                run = p.add_run(part[2:-2])
                run.bold = True
            else:
                p.add_run(part)

    # 保存 docx 文件
    doc.save(docx_file)
    print(f"转换完成: {docx_file}")

if __name__ == '__main__':
    md_file = r'F:\挖矿\课程设计报告.md'
    docx_file = r'F:\挖矿\课程设计报告.docx'
    create_docx_from_md(md_file, docx_file)
