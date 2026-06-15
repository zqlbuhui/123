"""后处理脚本：在 docx 中补充缺失的插入标注"""
from docx import Document
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

docx_path = r'F:\软件刘灿设计书\报告_v3.docx'
doc = Document(docx_path)


def add_placeholder_after(para_index, text):
    """在指定段落后插入标注"""
    new_p = OxmlElement('w:p')

    pPr = OxmlElement('w:pPr')
    jc = OxmlElement('w:jc')
    jc.set(qn('w:val'), 'center')
    pPr.append(jc)
    shd = OxmlElement('w:shd')
    shd.set(qn('w:val'), 'clear')
    shd.set(qn('w:color'), 'auto')
    shd.set(qn('w:fill'), 'FFF2CC')
    pPr.append(shd)
    new_p.append(pPr)

    r = OxmlElement('w:r')
    rPr = OxmlElement('w:rPr')
    b = OxmlElement('w:b')
    rPr.append(b)
    rFonts = OxmlElement('w:rFonts')
    rFonts.set(qn('w:ascii'), 'hei')
    rFonts.set(qn('w:hAnsi'), 'hei')
    rFonts.set(qn('w:eastAsia'), 'hei')
    rPr.append(rFonts)
    sz = OxmlElement('w:sz')
    sz.set(qn('w:val'), '22')
    rPr.append(sz)
    color = OxmlElement('w:color')
    color.set(qn('w:val'), 'CC0000')
    rPr.append(color)
    r.append(rPr)

    t = OxmlElement('w:t')
    t.text = text
    r.append(t)
    new_p.append(r)

    ref_para = doc.paragraphs[para_index]._element
    ref_para.addnext(new_p)


# 需要补充的标注 (段落索引, 标注文本)
missing = [
    (110, '⬆ 【此处插入图 A.2：四段式流水线数据流图（Stage 1~2）】 ⬆'),
    (174, '⬆ 【此处插入图 A.5：策略模式类图】 ⬆'),
    (238, '⬆ 【此处插入图 A.7：知识库 UCB 选择算法流程图】 ⬆'),
    (246, '⬆ 【此处插入图 A.7：知识库 UCB 选择算法流程图】 ⬆'),
]

for idx, text in sorted(missing, reverse=True):
    add_placeholder_after(idx, text)

doc.save(docx_path)
print('done')
