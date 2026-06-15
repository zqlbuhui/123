"""
课程设计报告 Markdown → DOCX 转换器 v3
封面 + 任务书 + 目录 + 正文（含插入标注） + 附录 A（Mermaid 图） + 附录 B（代码）
"""
import re
from docx import Document
from docx.shared import Pt, Cm, RGBColor, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.ns import qn, nsdecls
from docx.oxml import parse_xml
import os


# ============================================================
# 工具函数
# ============================================================

def set_cell_shading(cell, color_hex):
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:val="clear" w:color="auto" w:fill="{color_hex}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def set_run_cn(run, font_name='宋体', font_size=Pt(12), bold=False, color=None):
    run.font.name = font_name
    run.font.size = font_size
    run.bold = bold
    if color:
        run.font.color.rgb = color
    rpr = run._element.get_or_add_rPr()
    rFonts = rpr.find(qn('w:rFonts'))
    if rFonts is None:
        rFonts = parse_xml(f'<w:rFonts {nsdecls("w")}/>')
        rpr.insert(0, rFonts)
    rFonts.set(qn('w:eastAsia'), font_name)
    rFonts.set(qn('w:ascii'), font_name)
    rFonts.set(qn('w:hAnsi'), font_name)


def add_placeholder(doc, text):
    """添加插入标注（红色、加粗、居中）"""
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(6)
    p.paragraph_format.space_after = Pt(6)
    # 灰色背景
    pPr = p._element.get_or_add_pPr()
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:val="clear" w:color="auto" w:fill="FFF2CC"/>')
    pPr.append(shading)
    run = p.add_run(f'⬆ {text} ⬆')
    set_run_cn(run, '黑体', Pt(11), True, RGBColor(0xCC, 0x00, 0x00))
    return p


# ============================================================
# 样式设置
# ============================================================

def setup_styles(doc):
    style = doc.styles['Normal']
    style.font.name = '宋体'
    style.font.size = Pt(12)
    rpr = style.element.get_or_add_rPr()
    rFonts = rpr.find(qn('w:rFonts'))
    if rFonts is None:
        rFonts = parse_xml(f'<w:rFonts {nsdecls("w")}/>')
        rpr.insert(0, rFonts)
    rFonts.set(qn('w:eastAsia'), '宋体')

    configs = [
        ('Heading 1', '黑体', 18, True, WD_ALIGN_PARAGRAPH.LEFT),
        ('Heading 2', '黑体', 15, True, WD_ALIGN_PARAGRAPH.LEFT),
        ('Heading 3', '黑体', 13, True, WD_ALIGN_PARAGRAPH.LEFT),
        ('Heading 4', '黑体', 12, True, WD_ALIGN_PARAGRAPH.LEFT),
    ]
    for name, fn, sz, b, al in configs:
        s = doc.styles[name]
        s.font.name = fn
        s.font.size = Pt(sz)
        s.font.bold = b
        s.font.color.rgb = RGBColor(0, 0, 0)
        s.element.rPr.rFonts.set(qn('w:eastAsia'), fn)
        s.paragraph_format.alignment = al
        s.paragraph_format.space_before = Pt(12)
        s.paragraph_format.space_after = Pt(6)
        s.paragraph_format.line_spacing = 1.5

    if 'Code Block' not in [s.name for s in doc.styles]:
        cs = doc.styles.add_style('Code Block', WD_STYLE_TYPE.PARAGRAPH)
    else:
        cs = doc.styles['Code Block']
    cs.font.name = 'Consolas'
    cs.font.size = Pt(9)
    cs.font.color.rgb = RGBColor(30, 30, 30)
    cs.paragraph_format.space_before = Pt(0)
    cs.paragraph_format.space_after = Pt(0)
    cs.paragraph_format.line_spacing = 1.15
    cs.paragraph_format.left_indent = Cm(0.8)


# ============================================================
# 封面 / 任务书 / 目录
# ============================================================

def add_cover_page(doc):
    for _ in range(3):
        doc.add_paragraph()
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run('《软件开发综合实践》')
    set_run_cn(run, '黑体', Pt(22), True)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run('课 程 设 计 报 告')
    set_run_cn(run, '黑体', Pt(28), True)

    doc.add_paragraph()
    doc.add_paragraph()

    info = [
        ('题       目 ：', '基于 WorldQuant Brain 的 Alpha 因子自动搜索系统的设计与实现'),
        ('专 业 班 级 ：', '软件2306班'),
        ('学 生 姓 名 ：', '张杞菻'),
        ('学       号 ：', '231210400621'),
        ('指 导 教 师 ：', ''),
        ('课程设计时间：', '2026.6.3 — 2026.7.1'),
    ]
    for label, value in info:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.line_spacing = 2.0
        run = p.add_run(label)
        set_run_cn(run, '宋体', Pt(14))
        run = p.add_run(value)
        set_run_cn(run, '宋体', Pt(14), True)
        run.font.underline = True
    doc.add_page_break()


def add_task_page(doc):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(12)
    run = p.add_run('软件工程 专业软件开发综合实践课程设计任务书')
    set_run_cn(run, '黑体', Pt(16), True)

    tbl = doc.add_table(rows=8, cols=4)
    tbl.style = 'Table Grid'
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER

    def fill(r, c, text, bold=False, sz=Pt(10)):
        cell = tbl.rows[r].cells[c]
        cell.text = ''
        run = cell.paragraphs[0].add_run(text)
        set_run_cn(run, '宋体', sz, bold)

    tbl.rows[1].cells[1].merge(tbl.rows[1].cells[3])
    tbl.rows[2].cells[1].merge(tbl.rows[2].cells[3])
    tbl.rows[5].cells[1].merge(tbl.rows[5].cells[3])
    tbl.rows[6].cells[1].merge(tbl.rows[6].cells[3])
    tbl.rows[7].cells[1].merge(tbl.rows[7].cells[3])

    fill(0, 0, '学生姓名', True); fill(0, 1, '张杞菻')
    fill(0, 2, '专业班级', True); fill(0, 3, '软件2306')
    fill(1, 0, '学号', True); fill(1, 1, '231210400621')
    fill(2, 0, '题目', True)
    fill(2, 1, '基于 WorldQuant Brain 的 Alpha 因子自动搜索系统的设计与实现')
    fill(3, 0, '课题性质', True); fill(3, 1, '工程设计')
    fill(3, 2, '课题来源', True); fill(3, 3, '自拟课题')
    fill(4, 0, '指导教师', True); fill(4, 2, '同组姓名', True)
    fill(5, 0, '主要内容', True)
    fill(5, 1,
        '本课程设计实现了一个基于 WorldQuant Brain 平台的 Alpha 因子自动搜索引擎。'
        '系统采用四段式流水线架构（静态检查 → IS 模拟 → OOS 衰减验证 → 归因持久化），'
        '结合 AST 递归下降解析器、UCB 探索-利用知识库、自适应阈值调节、智能字段选择等核心技术，'
        '实现了对 analyst4（分析师预期）数据集的自动化 Alpha 因子搜索与优化。'
        '系统支持 Generate、Sweep、Mutate、Evolve、Tune、Pipeline、Retry OOS、Migrate 八种运行模式，'
        '通过策略模式引擎统一调度，具备断点续跑、异步写入、字段黑名单、交叉育种等工程化能力。')
    fill(6, 0, '任务要求', True)
    fill(6, 1,
        '综合运用软件工程相关理论、方法与工具，围绕实际或拟真的软件系统开发任务，'
        '完成需求分析、系统分析、系统设计、技术选型、编码实现、系统测试与总结反思等完整工程实践。'
        '报告应包括项目背景与需求分析、系统分析、系统设计、工程决策、系统实现、AI辅助开发实践、'
        '系统测试、项目管理与过程记录等内容，并给出必要的用例图、领域模型、时序图、类图、ER图、'
        '测试用例等支撑材料。')
    fill(7, 0, '参考文献', True)

    refs = [
        '[1] WorldQuant Brain 官方文档. https://brain.worldquantbrain.com',
        '[2] Kakushadze, Z. (2016). 101 Formulaic Alphas. Wilmott, 2016(84), 72-81.',
        '[3] WorldQuant Brain 小贴士系列（Tips 6, 14, 16）—— 参数调优方法论',
        '[4] 《Python 量化投资编程》. 电子工业出版社, 2022.',
        '[5] 《Head First 设计模式》. 中国电力出版社, 2022.',
        '[6] 《软件工程导论》. 清华大学出版社, 2023.',
        '[7] Myers, G. J. 《软件测试的艺术》. 机械工业出版社, 2023.',
    ]
    ref_cell = tbl.rows[7].cells[1]
    ref_cell.paragraphs[0].text = ''
    for ref in refs:
        p = ref_cell.add_paragraph()
        run = p.add_run(ref)
        set_run_cn(run, '宋体', Pt(9))
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(1)

    doc.add_paragraph()
    p = doc.add_paragraph()
    run = p.add_run('审查意见')
    set_run_cn(run, '宋体', Pt(12), True)
    doc.add_paragraph()
    doc.add_paragraph()
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = p.add_run('教研室主任签字：             2026年 5月 26日')
    set_run_cn(run, '宋体', Pt(12))
    doc.add_paragraph()
    p = doc.add_paragraph()
    run = p.add_run('说明：本表由指导教师填写，由教研室主任审核后下达给选题学生，装订在设计（论文）首页。')
    set_run_cn(run, '宋体', Pt(9))
    doc.add_page_break()


def add_toc_page(doc):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(18)
    run = p.add_run('目  录')
    set_run_cn(run, '黑体', Pt(18), True)

    toc = [
        (1, '项目背景与需求分析'), (2, '系统分析'), (3, '系统设计'),
        (4, '技术选型与工程决策'), (5, '系统实现'), (6, 'AI辅助开发实践'),
        (7, '系统测试'), (8, '项目管理与过程记录'), (9, '总结与反思'),
        (0, '参考文献'),
        (0, '附录 A：系统结构图（Mermaid 源码）'),
        (0, '附录 B：关键代码片段'),
    ]
    for num, title in toc:
        p = doc.add_paragraph()
        p.paragraph_format.line_spacing = 2.0
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        run = p.add_run(f'{num}  {title}' if num else f'      {title}')
        set_run_cn(run, '宋体', Pt(12))
    doc.add_page_break()


# ============================================================
# 正文渲染工具
# ============================================================

def parse_inline(text):
    parts = []
    pattern = r'(\*\*(.+?)\*\*|`(.+?)`|\*(.+?)\*)'
    last = 0
    for m in re.finditer(pattern, text):
        if m.start() > last:
            parts.append(('n', text[last:m.start()]))
        if m.group(2): parts.append(('b', m.group(2)))
        elif m.group(3): parts.append(('c', m.group(3)))
        elif m.group(4): parts.append(('i', m.group(4)))
        last = m.end()
    if last < len(text): parts.append(('n', text[last:]))
    if not parts: parts.append(('n', text))
    return parts


def add_rich_para(doc, text, indent=True):
    p = doc.add_paragraph()
    p.paragraph_format.line_spacing = 1.5
    p.paragraph_format.space_before = Pt(3)
    p.paragraph_format.space_after = Pt(3)
    if indent:
        p.paragraph_format.first_line_indent = Cm(0.74)
    for fmt, content in parse_inline(text):
        run = p.add_run(content)
        if fmt == 'b':
            set_run_cn(run, '宋体', Pt(12), True)
        elif fmt == 'c':
            set_run_cn(run, 'Consolas', Pt(10))
            shading = parse_xml(f'<w:shd {nsdecls("w")} w:val="clear" w:color="auto" w:fill="E8E8E8"/>')
            run._element.get_or_add_rPr().append(shading)
        elif fmt == 'i':
            set_run_cn(run, '宋体', Pt(12)); run.italic = True
        else:
            set_run_cn(run, '宋体', Pt(12))
    return p


def add_code_block(doc, code_text, lang=''):
    """添加代码块（灰色背景）"""
    for line in code_text.split('\n'):
        p = doc.add_paragraph(style='Code Block')
        pPr = p._element.get_or_add_pPr()
        shading = parse_xml(f'<w:shd {nsdecls("w")} w:val="clear" w:color="auto" w:fill="F2F2F2"/>')
        pPr.append(shading)
        run = p.add_run(line if line else ' ')
        set_run_cn(run, 'Consolas', Pt(9))


def add_md_table(doc, headers, rows):
    if not headers or not rows: return
    num_cols = len(headers)
    tbl = doc.add_table(rows=1 + len(rows), cols=num_cols)
    tbl.style = 'Table Grid'
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, h in enumerate(headers):
        cell = tbl.rows[0].cells[i]
        cell.text = ''
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(h)
        set_run_cn(run, '黑体', Pt(10), True)
        set_cell_shading(cell, 'D9E2F3')
    for r_idx, row in enumerate(rows):
        for c_idx, val in enumerate(row):
            if c_idx < num_cols:
                cell = tbl.rows[r_idx + 1].cells[c_idx]
                cell.text = ''
                run = cell.paragraphs[0].add_run(str(val))
                set_run_cn(run, '宋体', Pt(10))
    doc.add_paragraph()


def parse_table_lines(lines):
    headers, rows = [], []
    for line in lines:
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if all(re.match(r'^[-:]+$', c) for c in cells): continue
        if not headers: headers = cells
        else: rows.append(cells)
    return headers, rows


# ============================================================
# 附录渲染
# ============================================================

def add_mermaid_block(doc, title, mermaid_code):
    """添加一个 Mermaid 图的源码块"""
    # 小标题
    h = doc.add_heading(title, level=3)
    for run in h.runs:
        set_run_cn(run, '黑体', Pt(13), True)

    # 提示
    p = doc.add_paragraph()
    run = p.add_run('【以下为 Mermaid 源码，请在支持 Mermaid 的编辑器中渲染后插入正文对应位置】')
    set_run_cn(run, '宋体', Pt(10), True, RGBColor(0xCC, 0x00, 0x00))

    # 源码块
    add_code_block(doc, mermaid_code, 'mermaid')
    doc.add_paragraph()


def add_appendix_a(doc, md_content):
    """附录 A：系统结构图（Mermaid 源码）"""
    h = doc.add_heading('附录 A：系统结构图（Mermaid 源码）', level=1)
    for run in h.runs:
        set_run_cn(run, '黑体', Pt(18), True)

    p = doc.add_paragraph()
    run = p.add_run(
        '说明：以下所有图表均使用 Mermaid 语法编写。'
        '请将各图的 Mermaid 源码粘贴到 Mermaid 渲染工具（如 mermaid.live）中生成图片，'
        '然后插入到正文中标注的对应位置。'
    )
    set_run_cn(run, '宋体', Pt(11))
    p.paragraph_format.first_line_indent = Cm(0.74)
    p.paragraph_format.line_spacing = 1.5

    doc.add_paragraph()

    # 从 md 文件中提取附录 A 的所有 mermaid 块
    appendix_a_match = re.search(
        r'## 附录 A：系统结构图\s*\n(.*?)(?=## 附录 B|$)',
        md_content, re.DOTALL
    )
    if appendix_a_match:
        appendix_text = appendix_a_match.group(1)
        # 提取每个 mermaid 块及其标题
        # 格式：### A.X 标题\n```mermaid\n...\n```
        fig_pattern = r'### (A\.\d+\s+[^\n]+)\s*\n```mermaid\n(.*?)```'
        figures = re.findall(fig_pattern, appendix_text, re.DOTALL)
        for title, code in figures:
            add_mermaid_block(doc, title.strip(), code.strip())

    doc.add_page_break()


def add_appendix_b(doc, md_content):
    """附录 B：关键代码片段"""
    h = doc.add_heading('附录 B：关键代码片段', level=1)
    for run in h.runs:
        set_run_cn(run, '黑体', Pt(18), True)

    doc.add_paragraph()

    appendix_b_match = re.search(
        r'## 附录 B：关键代码片段\s*\n(.*?)$',
        md_content, re.DOTALL
    )
    if appendix_b_match:
        appendix_text = appendix_b_match.group(1)
        # 提取每个代码块及其标题
        # 格式：### B.X 标题\n```python\n...\n```
        code_pattern = r'### (B\.\d+\s+[^\n]+)\s*\n```python\n(.*?)```'
        snippets = re.findall(code_pattern, appendix_text, re.DOTALL)
        for title, code in snippets:
            h2 = doc.add_heading(title.strip(), level=3)
            for run in h2.runs:
                set_run_cn(run, '黑体', Pt(13), True)
            add_code_block(doc, code.strip(), 'python')
            doc.add_paragraph()

    doc.add_page_break()


# ============================================================
# 正文段落标注映射
# ============================================================
# key: 正文中出现的关键词（用于匹配段落）
# value: 标注文本（引用附录中的图/代码）

PLACEHOLDER_MAP = [
    # Section 3.1 总体架构设计
    ('四段式流水线架构，每段职责明确、逐级过滤', '【此处插入图 A.1：系统整体架构图】'),
    # Section 2.3.1 Generate 搜索流程
    ('用户启动 Generate', '【此处插入图 A.2：四段式流水线数据流图】'),
    # Section 5.1.1 AST 递归下降解析器
    ('文法定义：', '【此处插入图 A.3：AST 递归下降解析器流程图】'),
    # Section 3.2 功能模块设计
    ('系统通过策略模式引擎统一调度八种运行模式', '【此处插入图 A.4：AST 节点类型层次图】'),
    # Section 5.1.4 UCB 知识库
    ('UCB 公式：利用 + 探索', '【此处插入图 A.5：知识库 UCB 选择算法流程图】'),
    # Section 5.1.5 自适应阈值
    ('每 THRESHOLD_ADJUST_INTERVAL 代调整一次', '【此处插入图 A.6：自适应阈值调节流程图】'),
    # Section 5.2.4 异步写入队列
    ('生产者-消费者模式，解耦计算线程与 IO 线程', '【此处插入图 A.7：异步写入队列架构图】'),
    # Section 3.3.1 ER 图
    ('AlphaFactor ----< [Field]', '【此处插入图 A.12：SQLite 数据库 ER 图】'),
    # Section 3.4.1 Generate 搜索时序
    ('用户 → SearchEngine: start_generate()', '【此处插入图 A.11：策略模式类图】'),
    # Section 5.2.2 知识库
    ('采用 UCB（Upper Confidence Bound）探索-利用策略', '【此处插入图 A.5：知识库 UCB 选择算法流程图】'),
]


def check_and_add_placeholder(doc, text):
    """检查文本是否匹配标注映射，如果匹配则在段落后添加标注"""
    for keyword, placeholder_text in PLACEHOLDER_MAP:
        if keyword in text:
            add_placeholder(doc, placeholder_text)
            return


# ============================================================
# 主构建函数
# ============================================================

def build_document(md_file, output_file):
    with open(md_file, 'r', encoding='utf-8') as f:
        content = f.read()

    doc = Document()
    setup_styles(doc)

    sec = doc.sections[0]
    sec.page_width = Cm(21); sec.page_height = Cm(29.7)
    sec.top_margin = Cm(2.54); sec.bottom_margin = Cm(2.54)
    sec.left_margin = Cm(3.17); sec.right_margin = Cm(3.17)

    # 前置页
    add_cover_page(doc)
    add_task_page(doc)
    add_toc_page(doc)

    # ===== 正文（从 ## 1 到 ## 参考文献）=====
    lines = content.split('\n')

    # 找到正文起始
    start = 0
    for idx, line in enumerate(lines):
        if '## 1 项目背景与需求分析' in line:
            start = idx; break

    # 找到附录 A 起始（正文结束）
    end = len(lines)
    for idx, line in enumerate(lines):
        if '## 附录 A' in line:
            end = idx; break

    i = start
    in_code = False
    code_buf = []

    while i < end:
        line = lines[i]
        stripped = line.strip()

        # 代码块
        if stripped.startswith('```'):
            if in_code:
                add_code_block(doc, '\n'.join(code_buf))
                code_buf = []; in_code = False
            else:
                in_code = True
            i += 1; continue
        if in_code:
            code_buf.append(line)
            i += 1; continue

        # 表格
        if stripped.startswith('|') and '|' in stripped:
            tbl_lines = []
            while i < end and lines[i].strip().startswith('|'):
                tbl_lines.append(lines[i]); i += 1
            headers, rows = parse_table_lines(tbl_lines)
            if headers and rows: add_md_table(doc, headers, rows)
            continue

        if not stripped or stripped == '---':
            i += 1; continue

        # 二级标题 → Heading 1
        if stripped.startswith('## '):
            h = doc.add_heading(stripped[3:].strip(), level=1)
            for run in h.runs: set_run_cn(run, '黑体', Pt(18), True)
            i += 1; continue

        # 三级标题 → Heading 2
        if stripped.startswith('### '):
            h = doc.add_heading(stripped[4:].strip(), level=2)
            for run in h.runs: set_run_cn(run, '黑体', Pt(15), True)
            i += 1; continue

        # 四级标题 → Heading 3
        if stripped.startswith('#### '):
            h = doc.add_heading(stripped[5:].strip(), level=3)
            for run in h.runs: set_run_cn(run, '黑体', Pt(13), True)
            i += 1; continue

        # 无序列表
        if re.match(r'^[-*]\s+', stripped):
            text = re.sub(r'^[-*]\s+', '', stripped)
            p = doc.add_paragraph(style='List Bullet')
            p.paragraph_format.line_spacing = 1.5
            for fmt, c in parse_inline(text):
                run = p.add_run(c)
                if fmt == 'b': set_run_cn(run, '宋体', Pt(12), True)
                elif fmt == 'c': set_run_cn(run, 'Consolas', Pt(10))
                else: set_run_cn(run, '宋体', Pt(12))
            check_and_add_placeholder(doc, stripped)
            i += 1; continue

        # 有序列表
        m = re.match(r'^(\d+)\.\s+(.+)', stripped)
        if m:
            text = m.group(2)
            p = doc.add_paragraph(style='List Number')
            p.paragraph_format.line_spacing = 1.5
            for fmt, c in parse_inline(text):
                run = p.add_run(c)
                if fmt == 'b': set_run_cn(run, '宋体', Pt(12), True)
                elif fmt == 'c': set_run_cn(run, 'Consolas', Pt(10))
                else: set_run_cn(run, '宋体', Pt(12))
            i += 1; continue

        # 参考文献条目
        if re.match(r'^\[\d+\]', stripped):
            p = doc.add_paragraph()
            p.paragraph_format.line_spacing = 1.5
            p.paragraph_format.left_indent = Cm(0.74)
            p.paragraph_format.first_line_indent = Cm(-0.74)
            run = p.add_run(stripped)
            set_run_cn(run, '宋体', Pt(10.5))
            i += 1; continue

        # 普通段落
        add_rich_para(doc, stripped, indent=True)
        # 检查是否需要插入标注
        check_and_add_placeholder(doc, stripped)
        i += 1

    # ===== 参考文献（如果正文循环中没处理到）=====
    # 已在正文中处理

    # ===== 附录 A =====
    add_appendix_a(doc, content)

    # ===== 附录 B =====
    add_appendix_b(doc, content)

    # 保存
    doc.save(output_file)
    size_kb = os.path.getsize(output_file) / 1024
    print(f"报告已生成: {output_file}")
    print(f"文件大小: {size_kb:.1f} KB")


if __name__ == '__main__':
    md_path = r'F:\挖矿\课程设计报告.md'
    docx_path = r'F:\软件刘灿设计书\基于WorldQuant_Brain的Alpha因子自动搜索系统_课程设计报告.docx'
    build_document(md_path, docx_path)
