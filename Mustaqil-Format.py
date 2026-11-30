"""
mustaqil_format.py - Mustaqil ish DOCX formatlovchi.
QOIDALAR (qat'iy):
- Hamma matn: Times New Roman, 14pt
- Sarlavhalar ham: Times New Roman, 14pt, bold (kattalashtirilmaydi!)
- Abzaslar: qator oralig'i = 1.0 (1.25 EMAS), abzasdan keyin 6pt
- Formulalar: matn orasida qolib ketmaydi. Har bir formula
  alohida, markazda, oldi-orqasi bo'shliq bilan yoziladi.
"""
import re
from docx import Document
from docx.shared import Pt, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

FONT = "Times New Roman"
SIZE = 14
FORMULA_RE = re.compile(r"(?<![\w=])([A-Za-z]\s*=\s*[A-Za-z0-9][A-Za-z0-9/*^()+\-.]*)")

def _set_font(run, bold=False, italic=False):
    run.font.name = FONT
    run.font.size = Pt(SIZE)
    run.font.bold = bold
    run.font.italic = italic
    rPr = run._element.get_or_add_rPr()
    rFonts = rPr.find(qn('w:rFonts'))
    if rFonts is None:
        rFonts = OxmlElement('w:rFonts')
        rPr.append(rFonts)
    for a in ('w:ascii', 'w:hAnsi', 'w:cs', 'w:eastAsia'):
        rFonts.set(qn(a), FONT)

def _set_para(p, align=WD_ALIGN_PARAGRAPH.JUSTIFY, before=0, after=6, line_spacing=1.0, first_line=None, keep_next=False, keep_together=False):
    pf = p.paragraph_format
    pf.alignment = align
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.line_spacing_rule = WD_LINE_SPACING.SINGLE if line_spacing == 1.0 else WD_LINE_SPACING.MULTIPLE
    pf.line_spacing = line_spacing
    pf.widow_control = True
    if first_line is not None:
        pf.first_line_indent = Cm(first_line)
    pPr = p._p.get_or_add_pPr()
    if keep_next:
        pPr.append(OxmlElement('w:keepNext'))
    if keep_together:
        pPr.append(OxmlElement('w:keepLines'))

def new_document():
    doc = Document()
    for s in doc.sections:
        s.page_width, s.page_height = Cm(21), Cm(29.7)
        s.top_margin, s.bottom_margin = Cm(2), Cm(2)
        s.left_margin, s.right_margin = Cm(2), Cm(2)
    st = doc.styles['Normal']
    st.font.name = FONT
    st.font.size = Pt(SIZE)
    st.paragraph_format.space_after = Pt(6)
    st.paragraph_format.line_spacing = 1.0
    st.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
    st.element.rPr.rFonts.set(qn('w:eastAsia'), FONT)
    for name in ('Heading 1', 'Heading 2', 'Heading 3'):
        if name in doc.styles:
            hs = doc.styles[name]
            hs.font.name = FONT
            hs.font.size = Pt(SIZE)
            hs.font.bold = True
            hs.paragraph_format.space_before = Pt(12)
            hs.paragraph_format.space_after = Pt(6)
            hs.paragraph_format.line_spacing = 1.0
            hs.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
    return doc

def add_heading(doc, text):
    text = text.strip().strip('#').strip()
    if not text:
        return
    p = doc.add_paragraph()
    _set_para(p, align=WD_ALIGN_PARAGRAPH.CENTER, before=12, after=6, line_spacing=1.0, keep_next=True, keep_together=True)
    r = p.add_run(text.upper() if len(text) < 80 else text)
    _set_font(r, bold=True)
    return p

def add_formula(doc, formula):
    formula = formula.strip().strip('.').strip()
    if not formula:
        return
    p = doc.add_paragraph()
    _set_para(p, align=WD_ALIGN_PARAGRAPH.CENTER, before=6, after=6, line_spacing=1.15, keep_together=True)
    r = p.add_run(formula)
    _set_font(r, bold=False)
    return p

def add_paragraph(doc, text):
    text = (text or '').strip()
    if not text:
        return
    if text.startswith('#'):
        return add_heading(doc, text)
    parts = FORMULA_RE.split(text)
    for i, part in enumerate(parts):
        part = part.strip()
        if not part:
            continue
        if i % 2 == 1:
            add_formula(doc, part)
        else:
            p = doc.add_paragraph()
            _set_para(p, align=WD_ALIGN_PARAGRAPH.JUSTIFY, before=0, after=6, line_spacing=1.0, first_line=1.25)
            r = p.add_run(part)
            _set_font(r)

def add_text(doc, text):
    for line in (text or '').splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith('#'):
            add_heading(doc, line)
        elif line.upper().rstrip(':').strip() in ('KIRISH', 'XULOSA', 'FOYDALANILGAN ADABIYOTLAR', 'REJA', 'MUNDARIJA') and len(line) < 80:
            add_heading(doc, line)
        else:
            add_paragraph(doc, line)

def build_docx(title, body_text, filename):
    doc = new_document()
    if title:
        p = doc.add_paragraph()
        _set_para(p, align=WD_ALIGN_PARAGRAPH.CENTER, before=0, after=12, line_spacing=1.0, keep_next=True)
        r = p.add_run(title.strip().upper())
        _set_font(r, bold=True)
    add_text(doc, body_text)
    doc.save(filename)
    return filename
