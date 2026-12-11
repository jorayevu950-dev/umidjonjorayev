# -*- coding: utf-8 -*-
"""Tayyor Word hujjatni yakuniy tuzatish:
 1) mundarijada bob nomlari qalin va qora;
 2) reja (REJA / ПЛАН) bandlari kichik harflarda, raqamlari qalin;
 3) rus/ingliz tilidagi ishlarda qolib ketgan o'zbekcha so'zlar (BOB, «bepul rasm banki» va h.k.) tarjima qilinadi."""
import copy
import logging
import os
import re
import tempfile

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

log = logging.getLogger("docfix")

PLAN_TITLES = {"REJA", "РЕЖА", "ПЛАН", "PLAN", "OUTLINE"}
TOC_TITLES = {"MUNDARIJA", "МУНДАРИЖА", "СОДЕРЖАНИЕ", "ОГЛАВЛЕНИЕ", "CONTENTS", "TABLE OF CONTENTS", "MUNDARIJA:"}
REF_RE = re.compile(r"adabiyot|литератур|references|bibliograph|список|ro'yxat|рўйхат", re.I)
SUB_RE = re.compile(r"^\s*\d+(\.\d+)+\.?\s")

RU = {"chapter": "ГЛАВА", "img": "(бесплатная база изображений)", "toc": "СОДЕРЖАНИЕ", "plan": "ПЛАН",
      "intro": "ВВЕДЕНИЕ", "concl": "ЗАКЛЮЧЕНИЕ", "refs": "СПИСОК ИСПОЛЬЗОВАННОЙ ЛИТЕРАТУРЫ", "theme": "Тема:",
      "fig": "Рисунок", "table": "Таблица"}
EN = {"chapter": "CHAPTER", "img": "(free image bank)", "toc": "CONTENTS", "plan": "OUTLINE", "intro": "INTRODUCTION",
      "concl": "CONCLUSION", "refs": "REFERENCES", "theme": "Topic:", "fig": "Figure", "table": "Table"}


# ------------------------------------------------------------------ matn bilan ishlash (run darajasida)
def _ts(p):
    return list(p.iter(qn("w:t")))


def ptext(p):
    out = []
    for el in p.iter():
        if el.tag == qn("w:t"):
            out.append(el.text or "")
        elif el.tag == qn("w:tab"):
            out.append("\t")
    return "".join(out)


def sub_text(p, pattern, repl, flags=0):
    """Paragraf matnida regex bo'yicha almashtiradi (formatlash saqlanadi). O'zgargan bo'lsa True."""
    ts = _ts(p)
    if not ts:
        return False
    full = "".join(t.text or "" for t in ts)
    changed = False
    # chapdan o'ngga qayta-qayta: har safar offsetlarni yangilab
    for _ in range(20):
        m = re.search(pattern, full, flags)
        if not m:
            break
        new = m.expand(repl) if isinstance(repl, str) else repl(m)
        pos = 0
        done = False
        for t in ts:
            txt = t.text or ""
            a, b = pos, pos + len(txt)
            pos = b
            if b <= m.start() or a >= m.end() and not (m.start() == m.end() == a):
                continue
            s0 = max(m.start(), a) - a
            e0 = min(m.end(), b) - a
            if not done:
                t.text = txt[:s0] + new + txt[e0:]
                done = True
            else:
                t.text = txt[:s0] + txt[e0:]
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        full = "".join(t.text or "" for t in ts)
        changed = True
        if not done:
            break
        if re.search(pattern, full, flags) and new and re.search(pattern, new, flags):
            break
    return changed


def set_bold(p, color_black=True, bold=True):
    for r in p.iter(qn("w:r")):
        rpr = r.find(qn("w:rPr"))
        if rpr is None:
            rpr = OxmlElement("w:rPr")
            r.insert(0, rpr)
        for tag in ("w:b", "w:bCs"):
            el = rpr.find(qn(tag))
            if el is None:
                el = OxmlElement(tag)
                rpr.append(el)
            if bold:
                if qn("w:val") in el.attrib:
                    del el.attrib[qn("w:val")]
            else:
                el.set(qn("w:val"), "0")
        if color_black:
            col = rpr.find(qn("w:color"))
            if col is None:
                col = OxmlElement("w:color")
                rpr.append(col)
            col.set(qn("w:val"), "000000")
            for a in (qn("w:themeColor"), qn("w:themeShade"), qn("w:themeTint")):
                if a in col.attrib:
                    del col.attrib[a]


def _style_name(par):
    try:
        ps = par.find(qn("w:pPr"))
        st = ps.find(qn("w:pStyle")) if ps is not None else None
        return st.get(qn("w:val")) if st is not None else ""
    except Exception:  # noqa: BLE001
        return ""


# ------------------------------------------------------------------ til aniqlash
def detect_lang(texts):
    s = " ".join(texts)[:60000]
    cyr = len(re.findall(r"[А-Яа-яЁё]", s))
    lat = len(re.findall(r"[A-Za-z]", s))
    uzc = len(re.findall(r"[ЎўҚқҒғҲҳ]", s))
    if cyr > 0.5 * (cyr + lat + 1) and uzc < 6:
        return "ru"
    if lat > 0.5 * (cyr + lat + 1):
        en = len(re.findall(r"\b(the|and|of|is|are|with|that|this)\b", s, re.I))
        uz = len(re.findall(r"\b(va|bilan|uchun|bo'lib|hamda|ham|esa|yoki|bu)\b", s, re.I))
        if en > 25 and en > 2 * uz:
            return "en"
    return "uz"


# ------------------------------------------------------------------ tuzatishlar
def fix_foreign(paras, lang):
    L = RU if lang == "ru" else EN
    n = 0
    full = {  # butun paragraf shu so'z bo'lsa
        "MUNDARIJA": L["toc"], "REJA": L["plan"], "KIRISH": L["intro"], "XULOSA": L["concl"],
        "FOYDALANILGAN ADABIYOTLAR RO'YXATI": L["refs"], "FOYDALANILGAN ADABIYOTLAR": L["refs"]}
    for p in paras:
        t = ptext(p).strip()
        up = t.upper().replace("ʻ", "'").replace("’", "'")
        if up in full:
            if sub_text(p, r"^\s*.*$", full[up], re.S):
                n += 1
            continue
        for pat, rep in ((r"\b([IVXLC]+)\s+BOB\b\.?", lambda m: "%s %s." % (L["chapter"], m.group(1))),
                         (r"\(bepul rasm banki\)", L["img"]), (r"\bbepul rasm banki\b", L["img"].strip("()")),
                         (r"^\s*Mavzu\s*:", L["theme"]), (r"^Rasm(\s+\d+)", lambda m: L["fig"] + m.group(1)),
                         (r"^Jadval(\s+\d+)", lambda m: L["table"] + m.group(1))):
            if sub_text(p, pat, rep, re.I if pat.startswith(r"\(bepul") or "bepul" in pat else 0):
                n += 1
    return n


def fix_plan(paras):
    n = 0
    for idx, p in enumerate(paras):
        t = ptext(p).strip().rstrip(":").upper()
        if t not in PLAN_TITLES:
            continue
        count = 0
        for q in paras[idx + 1: idx + 20]:
            txt = ptext(q).strip()
            sname = _style_name(q).lower()
            if sname.startswith("heading") or sname.startswith("title"):
                break
            if not txt:
                continue
            if q.find(".//" + qn("w:br")) is not None and txt == "":
                break
            m = re.match(r"^(\d+\s*[\.\)])\s*(.*)$", txt, re.S)
            num, rest = (m.group(1), m.group(2)) if m else ("", txt)
            if not rest.strip():
                continue
            rest = rest.lower()
            for i, ch in enumerate(rest):
                if ch.isalpha():
                    rest = rest[:i] + ch.upper() + rest[i + 1:]
                    break
            # shablon: birinchi run xossalari
            first = next(q.iter(qn("w:r")), None)
            rpr = copy.deepcopy(first.find(qn("w:rPr"))) if first is not None and first.find(qn("w:rPr")) is not None else None
            for child in list(q):
                if child.tag != qn("w:pPr"):
                    q.remove(child)

            def mk(text, bold):
                r = OxmlElement("w:r")
                if rpr is not None:
                    r.append(copy.deepcopy(rpr))
                tmp = OxmlElement("w:t")
                tmp.text = text
                tmp.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                r.append(tmp)
                q.append(r)
                rp = r.find(qn("w:rPr"))
                if rp is None:
                    rp = OxmlElement("w:rPr")
                    r.insert(0, rp)
                for tag in ("w:b", "w:bCs"):
                    el = rp.find(qn(tag))
                    if el is None:
                        el = OxmlElement(tag)
                        rp.insert(0, el)
                    if bold:
                        if qn("w:val") in el.attrib:
                            del el.attrib[qn("w:val")]
                    else:
                        el.set(qn("w:val"), "0")

            if num:
                mk(num + " ", True)
            mk(rest, False)
            count += 1
            n += 1
            if REF_RE.search(rest) or count >= 14:
                break
    return n


def fix_toc(paras):
    n = 0
    i = 0
    L = len(paras)
    while i < L:
        t = ptext(paras[i]).strip().rstrip(":").upper()
        if t in TOC_TITLES:
            miss = 0
            for q in paras[i + 1: i + 60]:
                txt = ptext(q).strip()
                if not txt:
                    continue
                is_toc = bool(re.search(r"(\.{3,}|…|\t)\s*\d+\s*$", txt)) or (q.find(".//" + qn("w:tab")) is not None and re.search(r"\d\s*$", txt))
                if not is_toc:
                    miss += 1
                    if miss >= 2:
                        break
                    continue
                miss = 0
                if SUB_RE.match(txt):
                    set_bold(q, True, bold=False)       # kichik bandlar: oddiy, qora
                else:
                    set_bold(q, True, bold=True)         # bob / kirish / xulosa / adabiyotlar: qalin, qora
                    n += 1
        i += 1
    return n


def fix_document(doc):
    body = doc.element.body
    paras = list(body.iter(qn("w:p")))
    texts = [ptext(p) for p in paras]
    lang = detect_lang(texts)
    stat = {"lang": lang, "foreign": 0, "plan": 0, "toc": 0}
    if lang in ("ru", "en"):
        stat["foreign"] = fix_foreign(paras, lang)
    stat["plan"] = fix_plan(paras)
    stat["toc"] = fix_toc(paras)
    return stat


def fix_file(path):
    """Fayl joyida tuzatiladi; xatoda fayl o'zgarmaydi. (path qaytariladi)"""
    if not str(path).lower().endswith(".docx") or not os.path.exists(path):
        return path
    try:
        doc = Document(path)
        stat = fix_document(doc)
        if stat["foreign"] or stat["plan"] or stat["toc"]:
            fd, tmp = tempfile.mkstemp(suffix=".docx", dir=os.path.dirname(path) or None)
            os.close(fd)
            doc.save(tmp)
            os.replace(tmp, path)
            log.info("docfix: %s %s", os.path.basename(path), stat)
    except Exception:  # noqa: BLE001
        log.warning("docfix ishlamadi: %s", path, exc_info=True)
    return path
