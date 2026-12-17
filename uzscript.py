# -*- coding: utf-8 -*-
"""O'zbek yozuvlari: lotin (amaldagi) -> kirill va yangi alifbo (Ö Ğ Ş Ç; 2026-yil 21-oktabr qonuni).

Matnni har doim amaldagi lotin imlosida yozamiz, so'ng shu yerda aniq qoidalar bilan o'giramiz.
  to_new : o' -> ö,  g' -> ğ,  sh -> ş,  ch -> ç   (ng o'zgarmaydi; tutuq belgisi ʼ)
  to_cyr : lotin -> o'zbek kirill (ў ғ қ ҳ ш ч нг ё ю я ц ъ)
HTML teglar, havolalar, /buyruqlar, @nomlar, kod va chet el so'zlari (Python, HTML, ...) o'zgarmaydi.
"""
import io
import re

APOS = "'‘’ʻʼ`´"
_A = "[" + re.escape(APOS) + "]"

# o'zgartirilmaydigan so'zlar (kichik harfda)
KEEP = {"python", "html", "css", "javascript", "js", "telegram", "word", "excel", "powerpoint", "pdf", "docx", "pptx",
        "zip", "dxf", "dwg", "autocad", "matlab", "mathcad", "api", "ocr", "payme", "click", "wikipedia", "pixabay",
        "github", "railway", "supabase", "openai", "gemini", "claude", "anthropic", "kn", "mpa", "gpa", "mm", "sm",
        "kg", "gost", "iso", "url", "http", "https", "www", "lex", "uz", "com", "org", "ru", "ai", "pc", "ms", "sql",
        "xml", "json", "csv", "png", "jpg", "jpeg", "svg", "tex", "latex", "numpy", "matplotlib", "wi", "fi", "wifi"}

# himoyalanadigan bo'laklar: teglar, havolalar, buyruqlar, nomlar, HTML-entitilar, kod
_PROTECT = re.compile(
    r"(<[^>]+>|https?://\S+|www\.\S+|\b[\w.-]+@[\w.-]+\.\w+\b|(?<![\w])/[A-Za-z_]+|(?<![\w])@\w+|&[a-z]+;|&#\d+;|`[^`]*`)")
_WORD = re.compile(r"[A-Za-z" + re.escape(APOS) + r"ÖöĞğŞşÇç]+")


def _foreign(w):
    lw = w.lower().strip("'")
    if lw in KEEP:
        return True
    plain = re.sub(_A, "", lw)
    if "w" in plain or re.search(r"c(?!h)", plain):     # o'zbekchada w va yolg'iz c yo'q
        return True
    return False


# --------------------------------------------------------------------------- yangi alifbo
def _new_word(w):
    s = w
    s = re.sub(r"([Oo])" + _A, lambda m: "Ö" if m.group(1) == "O" else "ö", s)
    s = re.sub(r"([Gg])" + _A, lambda m: "Ğ" if m.group(1) == "G" else "ğ", s)
    s = re.sub(r"(?i)sh", lambda m: {"sh": "ş", "Sh": "Ş", "SH": "Ş", "sH": "ş"}[m.group(0)], s)
    s = re.sub(r"(?i)ch", lambda m: {"ch": "ç", "Ch": "Ç", "CH": "Ç", "cH": "ç"}[m.group(0)], s)
    s = re.sub(_A, "ʼ", s)                                  # qolgan tutuq belgisi
    return s


# --------------------------------------------------------------------------- kirill
_CYR1 = {"a": "а", "b": "б", "d": "д", "f": "ф", "g": "г", "h": "ҳ", "i": "и", "j": "ж", "k": "к", "l": "л",
         "m": "м", "n": "н", "o": "о", "p": "п", "q": "қ", "r": "р", "s": "с", "t": "т", "u": "у", "v": "в",
         "x": "х", "y": "й", "z": "з", "e": "е"}


def _cyr_word(w):
    out = []
    i, n = 0, len(w)
    while i < n:
        c = w[i]
        lc = c.lower()
        nxt = w[i + 1] if i + 1 < n else ""
        lnx = nxt.lower()
        up = c.isupper()
        nxt_up = nxt.isupper()

        def put(cy, force_upper=None):
            u = up if force_upper is None else force_upper
            out.append(cy.upper() if u else cy)
        if lc in "oO" and nxt and nxt in APOS:
            put("ў"); i += 2; continue
        if lc == "g" and nxt and nxt in APOS:
            put("ғ"); i += 2; continue
        if lc == "s" and lnx == "h":
            put("ш"); i += 2; continue
        if lc == "c" and lnx == "h":
            put("ч"); i += 2; continue
        if lc == "n" and lnx == "g":
            # "ng" -> "нг" (alohida qoida: n + g)
            put("н"); i += 1; continue
        if lc == "y" and lnx in ("a", "o", "u") and not (lnx == "o" and i + 2 < n and w[i + 2] in APOS):
            put({"a": "я", "o": "ё", "u": "ю"}[lnx], up); i += 2; continue
        if lc == "y" and lnx == "e":
            put("е"); i += 2; continue
        if lc == "t" and lnx == "s":
            put("ц"); i += 2; continue
        if lc == "e" and i == 0:
            put("э"); i += 1; continue
        if c in APOS:
            out.append("ъ"); i += 1; continue
        if lc in _CYR1:
            put(_CYR1[lc]); i += 1; continue
        if c in "Öö":
            put("ў", c == "Ö"); i += 1; continue
        if c in "Ğğ":
            put("ғ", c == "Ğ"); i += 1; continue
        if c in "Şş":
            put("ш", c == "Ş"); i += 1; continue
        if c in "Çç":
            put("ч", c == "Ç"); i += 1; continue
        out.append(c)
        i += 1
    res = "".join(out)
    # butun so'z bosh harflarda bo'lsa (KIRISH) — "Sh" kabi birikmalar ham bosh harfda
    if len(w) > 1 and w.isupper():
        res = res.upper()
    return res


def _conv_text(text, fn):
    def word(m):
        w = m.group(0)
        if _foreign(w):
            return w
        return fn(w)
    return _WORD.sub(word, text)


def convert(text, script):
    """script: 'uzn' (yangi alifbo) | 'uzc' (kirill) | boshqa -> o'zgarishsiz."""
    if not text or script not in ("uzn", "uzc"):
        return text
    fn = _new_word if script == "uzn" else _cyr_word
    parts = _PROTECT.split(str(text))
    out = []
    for i, p in enumerate(parts):
        out.append(p if i % 2 else _conv_text(p, fn))
    return "".join(out)


def to_new(text):
    return convert(text, "uzn")


def to_cyr(text):
    return convert(text, "uzc")


# --------------------------------------------------------------------------- fayllar
def convert_docx_bytes(data, script):
    import docx
    from docx.oxml.ns import qn
    d = docx.Document(io.BytesIO(data))
    roots = [d.element.body]
    for s in d.sections:
        for part in (s.header, s.footer, s.first_page_header, s.first_page_footer):
            try:
                if part.is_linked_to_previous:      # mavjud bo'lmagan kolontitulni yaratib yubormaslik uchun
                    continue
                roots.append(part._element)
            except Exception:  # noqa: BLE001
                pass
    for root in roots:
        for t in root.iter(qn("w:t")):
            if t.text:
                t.text = convert(t.text, script)
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def convert_pptx_path(path, script):
    from pptx import Presentation

    def frame(tf):
        for p in tf.paragraphs:
            for r in p.runs:
                r.text = convert(r.text, script)

    def walk(shapes):
        for sh in shapes:
            if getattr(sh, "has_text_frame", False) and sh.has_text_frame:
                frame(sh.text_frame)
            if getattr(sh, "has_table", False) and sh.has_table:
                for row in sh.table.rows:
                    for c in row.cells:
                        frame(c.text_frame)
            if sh.shape_type == 6:      # guruh
                walk(sh.shapes)
    prs = Presentation(path)
    for sl in prs.slides:
        walk(sl.shapes)
        if sl.has_notes_slide:
            frame(sl.notes_slide.notes_text_frame)
    prs.save(path)


def convert_file(path, script):
    """Tayyor .docx / .pptx faylni joyida yozuvga o'giradi. Xato bo'lsa fayl o'zgarmaydi."""
    if script not in ("uzn", "uzc"):
        return path
    low = str(path).lower()
    try:
        if low.endswith(".docx"):
            data = open(path, "rb").read()
            new = convert_docx_bytes(data, script)
            open(path, "wb").write(new)
        elif low.endswith(".pptx"):
            convert_pptx_path(path, script)
    except Exception:  # noqa: BLE001
        pass
    return path


def deep(obj, script):
    """dict/list ichidagi hamma matnni o'giradi."""
    if script not in ("uzn", "uzc"):
        return obj
    if isinstance(obj, str):
        return convert(obj, script)
    if isinstance(obj, list):
        return [deep(x, script) for x in obj]
    if isinstance(obj, tuple):
        return tuple(deep(x, script) for x in obj)
    if isinstance(obj, dict):
        return {k: deep(v, script) for k, v in obj.items()}
    return obj
