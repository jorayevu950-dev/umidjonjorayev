# -*- coding: utf-8 -*-
"""Nazariy mexanika: masalani yechib, HGI hisobotidagi shaklda Word (.docx) qilib beradi.

Shakl: sarlavha (Heading 2) -> «Berilgan:» -> sxema (rasm + izoh) -> «Yechish.» -> tenglamalar
(Word'ning haqiqiy formulalari, markazda) -> «Javob:». Uslublar nazmex_template.docx dan olinadi
(foydalanuvchining namunaviy hujjati bilan bir xil).
"""
import io
import logging
import os
import re

log = logging.getLogger(__name__)
HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "nazmex_template.docx")

PROMPT = """Sen Nazariy mexanika (statika, kinematika, dinamika) bo'yicha tajribali o'qituvchisan.
Talaba masalasini yech va hisobot shaklida JSON qilib qaytar.

MASALA:
{problem}
{topic_line}
TALABLAR:
1. Hamma formulalar LaTeX'da, lekin teskari chiziq (\\) o'rniga "@" belgisini yoz (masalan @frac{{a}}{{b}}, @sum, @alpha, @cdot, @sqrt{{x}}, @vec{{F}}).
2. Matn ichidagi qisqa formulalar $...$ ichida, alohida qatordagi tenglamalar "eqs" ro'yxatida (har biri $ belgisiz, sof LaTeX).
3. Avval berilganlar, keyin: kuchlarni/tezliklarni ko'rsat, tenglamalarni yoz (masalan @sum F_{{kx}}=0), sonlarni qo'yib hisobla, tekshiruv.
4. Sonlarni aniq hisobla, o'lchov birligini yoz (kN, m, sm/s ...). Hisob-kitobda xato qilma.
5. Matn {lang}.
JSON:
{{"title": "<qisqa sarlavha>",
 "given": "Berilgan: ... (qisqa matn, formulalar $...$ ichida)",
 "scheme": "<sxema izohi, masalan: Hisob sxemasi>",
 "steps": [{{"text": "<qadam matni, $...$ formulalar bilan>", "eqs": ["<LaTeX>", "<LaTeX>"]}}],
 "answer": "<Javob: ... qisqa, formulalar $...$ ichida>"}}"""


def _norm(s):
    return str(s or "").replace("\\\\", "@").replace("\\", "@")


def solve(problem, topic="", lang_directive="o'zbek tilida"):
    """AI yechimi (dict) — nazmex hisobot tuzilmasi."""
    import ai_engine
    prompt = PROMPT.format(problem=str(problem)[:3000], topic_line=("MAVZU: %s\n" % topic if topic else ""), lang=lang_directive)
    data = ai_engine._json_call(prompt, max_tokens=3500, temperature=0.2)
    if not isinstance(data, dict) or not data.get("steps"):
        raise ValueError("Yechim olinmadi")
    steps = []
    for st in data.get("steps")[:16]:
        if isinstance(st, dict):
            steps.append({"text": _norm(st.get("text")), "eqs": [_norm(e) for e in (st.get("eqs") or [])][:6]})
        else:
            steps.append({"text": _norm(st), "eqs": []})
    return {"title": str(data.get("title") or topic or "Masala")[:160], "given": _norm(data.get("given")),
            "scheme": str(data.get("scheme") or "Masala sxemasi")[:100], "steps": steps, "answer": _norm(data.get("answer"))}


# ----------------------------------------------------------------------------- docx
_INLINE = re.compile(r"\$([^$]+)\$")


def _add_text_with_math(p, text, bold_prefix=None):
    """Paragrafga matn + $inline$ formulalarni (Word formulasi) qo'shadi. «Berilgan:» kabi boshlanish qalin."""
    import omml
    from lxml import etree
    text = str(text or "")
    if bold_prefix and text.lower().startswith(bold_prefix.lower()):
        r = p.add_run(text[:len(bold_prefix)])
        r.bold = True
        text = text[len(bold_prefix):]
    pos = 0
    for m in _INLINE.finditer(text):
        if m.start() > pos:
            p.add_run(text[pos:m.start()])
        try:
            para = omml.latex_to_omath(m.group(1))
            omath = para.find("{%s}oMath" % omml.M_NS)
            p._p.append(omath)
        except Exception:  # noqa: BLE001
            p.add_run(omml.latex_to_text(m.group(1)))
        pos = m.end()
    if pos < len(text):
        p.add_run(text[pos:])


def _display(doc, latex, style="Body Text"):
    import omml
    p = doc.add_paragraph(style=style)
    try:
        p._p.append(omml.latex_to_omath(latex))
    except Exception:  # noqa: BLE001
        p.add_run(omml.latex_to_text(latex))
    return p


def _picture(doc, photo_raw, caption):
    from docx.shared import Cm
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(photo_raw))
        w, h = im.size
        width = Cm(12.5)
        k = min(1.0, Cm(9.5) / (width * h / w))
        p = doc.add_paragraph(style="Captioned Figure")
        p.add_run().add_picture(io.BytesIO(photo_raw), width=int(width * k))
        doc.add_paragraph(caption, style="Image Caption")
    except Exception:  # noqa: BLE001
        log.warning("Sxema rasmini qo'shib bo'lmadi", exc_info=True)


def build_docx(res, photo_raw=None, heading1=None, lang="uz"):
    """res — solve() natijasi. Qaytaradi: docx baytlari."""
    import docx
    doc = docx.Document(TEMPLATE)
    if heading1:
        doc.add_paragraph(heading1, style="Heading 1")
    doc.add_paragraph(res.get("title") or "Masala", style="Heading 2")
    p = doc.add_paragraph(style="First Paragraph")
    given = res.get("given") or ""
    L = {"uz": ("Berilgan:", "Yechish.", "Javob:", "Masala sxemasi"),
         "ru": ("Дано:", "Решение.", "Ответ:", "Схема задачи")}.get(lang, ("Berilgan:", "Yechish.", "Javob:", "Masala sxemasi"))
    if not given.lower().startswith(L[0][:-1].lower()):
        given = L[0] + " " + given
    _add_text_with_math(p, given, bold_prefix=L[0])
    if photo_raw:
        _picture(doc, photo_raw, res.get("scheme") or L[3])
    first = True
    for st in res.get("steps") or []:
        txt = st.get("text") or ""
        if first and not txt.lower().startswith(L[1][:-1].lower()):
            txt = L[1] + " " + txt
        p = doc.add_paragraph(style="Body Text")
        _add_text_with_math(p, txt, bold_prefix=L[1])
        first = False
        for eq in st.get("eqs") or []:
            _display(doc, eq)
    ans = res.get("answer") or ""
    if not ans.lower().startswith(L[2][:-1].lower()):
        ans = L[2] + " " + ans
    p = doc.add_paragraph(style="Javob")
    _add_text_with_math(p, ans, bold_prefix=L[2])
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()
