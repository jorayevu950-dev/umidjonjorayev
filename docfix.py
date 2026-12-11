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


# ------------------------------------------------------------------ o'zbekcha qolgan matnlarni tarjima qilish
UZ_MARK = re.compile(r"(?:\b(?:va|bilan|uchun|hamda|esa|yoki|bo'yicha|amaliy|jihatlar|tahlil|usullari|turlari|"
                     r"xulosa|natijalar|tizim|qurilma|ishda|ishning|maqsadi|qo'llash|tavsiya|sifatida|kelgusida)\b"
                     r"|[a-z]+(?:lar|ning|dagi|larning|lari|ish|ishi|ligi|lik)\b|o['\u02bb\u2019]|g['\u02bb\u2019]|\bsh\b)", re.I)
LAT = re.compile(r"[A-Za-z]")
CYR = re.compile(r"[\u0400-\u04FF]")
PREFIX = re.compile(r"^\s*((?:ГЛАВА|CHAPTER)\s+[IVXLC]+\.\s*|\d+(?:\.\d+)*\.?\s+|(?:Рисунок|Таблица|Figure|Table)\s+\d+\.\s*|"
                    r"(?:НА ТЕМУ|ТЕМА|Тема|ON THE TOPIC|Topic)\s*:\s*)", re.I)


IMG_SUFFIX = re.compile(r"\((?:бесплатная база изображений|free image bank)\)\s*$", re.I)


def _is_uz_paragraph(t):
    s = t.strip()
    if len(s) < 6:
        return False
    lat, cyr = len(LAT.findall(s)), len(CYR.findall(s))
    if lat < 5 or lat < 2.2 * cyr:
        return False
    return len(UZ_MARK.findall(s)) >= 1 or lat > 30


def _llm_translate(items, target):
    """items: [str]. Qaytadi: [str] (xatoda None)."""
    import json
    import ai_engine
    import config
    name = "rus" if target == "ru" else "ingliz"
    out = []
    for i in range(0, len(items), 25):
        chunk = items[i:i + 25]
        prompt = ("Quyidagi JSON ro'yxatidagi har bir matnni %s tiliga TARJIMA qil (ilmiy-texnik uslub). Qoidalar: "
                  "raqamlar, formulalar, lotin belgilari (RLC, Furye/Laplas kabi atamalar rus tilida: Фурье, Лаплас), "
                  "qavs va tinish belgilari o'z joyida qolsin; BOSH HARFLAR bilan yozilgan matn BOSH HARFLAR bilan qolsin; "
                  "izoh qo'shma. Faqat JSON ro'yxat qaytar: [\"..\", ..] — xuddi shuncha element, xuddi shu tartibda.\n\n%s"
                  % (name, json.dumps(chunk, ensure_ascii=False)))
        res = None
        models = ai_engine._models_of(getattr(config, "ANTHROPIC_MODEL", ""), [config.ANTHROPIC_MODEL])
        for model in models:
            for _ in range(2):
                try:
                    raw = ai_engine._anthropic_raw(model, [{"type": "text", "text": prompt}], 6000,
                                                   "Sen professional tarjimonsan. Faqat JSON qaytar.", 120)
                except Exception as exc:  # noqa: BLE001
                    log.warning("Tarjima xatosi: %s", str(exc)[:150])
                    continue
                t = re.sub(r"^```(?:json)?|```$", "", (raw or "").strip(), flags=re.M).strip()
                a, b = t.find("["), t.rfind("]")
                try:
                    arr = json.loads(t[a:b + 1])
                except ValueError:
                    continue
                if isinstance(arr, list) and len(arr) == len(chunk) and all(isinstance(x, str) for x in arr):
                    res = arr
                    break
            if res:
                break
        if not res:
            return None
        out.extend(res)
    return out


def _replace_text(p, new):
    ts = _ts(p)
    if not ts:
        return
    ts[0].text = new
    ts[0].set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    for t in ts[1:]:
        t.text = ""


NASHR = ((r"(\d+)-nashr\.?", r"\1-е изд."), (r"\bToshkent\b", "Ташкент"), (r"\bnashriyoti?\b", "изд-во"))


def translate_foreign(paras, lang, translator=None):
    """Rus/ingliz ishdagi o'zbekcha (lotin) paragraflarni tarjima qiladi. Adabiyotlar ro'yxati (xalqaro nomlar) tegilmaydi."""
    translator = translator or _llm_translate
    in_refs = False
    todo = []                       # (par, prefix, body)
    nrefs = 0
    for p in paras:
        t = ptext(p).strip()
        if not t:
            continue
        if _style_name(p).lower().startswith("heading") or t.isupper():
            in_refs = bool(REF_RE.search(t)) and len(t) < 80
        if in_refs:
            if lang == "ru" and re.search(r"nashr|Toshkent", t):
                if sub_text(p, NASHR[0][0], NASHR[0][1]):
                    nrefs += 1
                sub_text(p, NASHR[1][0], NASHR[1][1])
            continue
        m = PREFIX.match(t)
        pre = m.group(0) if m else ""
        body = t[len(pre):].strip()
        ms = IMG_SUFFIX.search(body)
        suf = ""
        if ms:
            suf = " " + ms.group(0)
            body = body[:ms.start()].strip()
        if _is_uz_paragraph(body):
            todo.append((p, pre, body, suf))
    if not todo:
        return nrefs
    tr = translator([x[2] for x in todo], lang)
    if not tr:
        return nrefs
    n = 0
    for (p, pre, body, suf), new in zip(todo, tr):
        new = new.strip()
        if not new or _is_uz_paragraph(new):
            continue
        if body.isupper():
            new = new.upper()
        _replace_text(p, (pre if pre else "") + new + suf)
        n += 1
    return n + nrefs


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
        try:
            stat["foreign"] += translate_foreign(paras, lang)
        except Exception:  # noqa: BLE001
            log.warning("Tarjima ishlamadi", exc_info=True)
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
