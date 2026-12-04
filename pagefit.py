# -*- coding: utf-8 -*-
"""
Hujjat betlari sonini ANIQ moslash (talab qilingan «15 bet» = 15 bet).

make_docx.py hujjatining joylashuvi (A4, Times New Roman 14, 1,5 interval, 3 sm chap /
1,5 sm o'ng hoshiya, har bob yangi betdan) shu yerda hisoblanadi, so'ng matn
kerak bo'lsa qisqartiriladi yoki zaxira abzatslar qo'shiladi.

LibreOffice (Word bilan bir xil shrift o'lchamlari) natijalariga moslab sozlangan.
"""

import math
import re

# ---------------------------------------------------------------------------
# Sahifa o'lchamlari (punkt)
# ---------------------------------------------------------------------------
PAGE_H = 728.0          # 29,7 sm - 2 sm - 2 sm = 25,7 sm
TEXT_W = 467.7          # 21 sm - 3 sm - 1,5 sm = 16,5 sm
INDENT = 28.35          # 1 sm abzats boshi
LINE_14 = 24.13         # 14 pt, 1,5 interval
LINE_15 = 25.85         # 15 pt sarlavha, 1,5 interval
LINE_12 = 13.8          # 12 pt, 1,0 interval (rasm izohi)

# Times-Roman belgi kengliklari (1000 birlik)
_W = {" ": 250, "!": 333, '"': 408, "#": 500, "$": 500, "%": 833, "&": 778, "'": 180, "(": 333,
      ")": 333, "*": 500, "+": 564, ",": 250, "-": 333, ".": 250, "/": 278, ":": 278, ";": 278,
      "<": 564, "=": 564, ">": 564, "?": 444, "@": 921, "[": 333, "]": 333, "^": 469, "_": 500,
      "ʻ": 333, "ʼ": 333, "‘": 333, "’": 333, "“": 444, "”": 444, "«": 500, "»": 500,
      "—": 1000, "–": 500, "№": 700}
for _c, _w in zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                  (722, 667, 667, 722, 611, 556, 722, 722, 333, 389, 722, 611, 889, 722, 722,
                   556, 722, 667, 556, 611, 722, 722, 944, 722, 722, 611)):
    _W[_c] = _w
for _c, _w in zip("abcdefghijklmnopqrstuvwxyz",
                  (444, 500, 444, 500, 444, 333, 500, 500, 278, 278, 500, 278, 778, 500, 500,
                   500, 500, 333, 389, 278, 500, 500, 722, 500, 500, 444)):
    _W[_c] = _w
for _c in "0123456789":
    _W[_c] = 500


def _width(text, size, bold=False):
    total = 0
    for ch in text:
        total += _W.get(ch, 520)
    w = total * size / 1000.0
    return w * (1.07 if bold else 1.0)


def count_lines(text, size=14, first_indent=0.0, left_indent=0.0, bold=False, avail=TEXT_W):
    """Matn necha qator bo'lishini so'z-so'z o'rab hisoblaydi."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if not text:
        return 1
    width_limit = avail - left_indent
    lines = 1
    cur = first_indent
    space = _W[" "] * size / 1000.0
    for word in text.split(" "):
        w = _width(word, size, bold)
        if cur == first_indent and cur + w <= width_limit or cur == 0:
            cur += w
            continue
        if cur + space + w <= width_limit:
            cur += space + w
        else:
            lines += 1
            cur = w
            while cur > width_limit:  # juda uzun so'z
                lines += 1
                cur -= width_limit
    return lines


# ---------------------------------------------------------------------------
# Bo'lim (section) joylashuvi
# ---------------------------------------------------------------------------
class _Layout:
    """Bitta bo'limni (yangi betdan boshlanadi) sahifalarga joylaydi."""

    def __init__(self):
        self.y = 0.0
        self.pages = 1

    def _new_page(self):
        self.pages += 1
        self.y = 0.0

    def remaining(self):
        return PAGE_H - self.y

    def heading(self, height, next_min):
        """Sarlavha keyingi blokning kamida bir necha qatori bilan birga turadi."""
        if self.remaining() < height + next_min:
            self._new_page()
        self.y += height

    def para(self, lines, line_h, before=0.0, after=0.0):
        self.y += before
        left = lines
        while left > 0:
            fit = int((PAGE_H - self.y + 0.01) // line_h)
            if fit >= left:
                self.y += left * line_h
                left = 0
                break
            # sahifaga sig'maydi: yetim/bevaosita qator (widow/orphan) qoidalari
            if fit < 2:
                self._new_page()
                continue
            take = fit
            if left - take < 2:
                take = left - 2
                if take < 2:
                    self._new_page()
                    continue
            self.y += take * line_h
            left -= take
            self._new_page()
        self.y += after

    def block(self, height, before=0.0, after=0.0):
        """Bo'linmaydigan blok (rasm)."""
        need = before + height
        if self.remaining() < need:
            self._new_page()
        self.y += need + after

    def last_page_lines(self):
        return self.y / LINE_14


def _image_height(sub):
    """Rasm joylashgan blokning balandligi (rasm + izoh), punktda."""
    path = sub.get("image")
    if not path:
        return 0.0
    import os

    if not os.path.exists(path):
        return 0.0
    width_cm = 11.5
    ratio = 0.68
    try:
        from PIL import Image

        with Image.open(path) as im:
            w, h = im.size
        if w and h:
            ratio = h / w
            if h > w:
                width_cm = 9.0
    except Exception:  # noqa: BLE001
        pass
    img_h = width_cm * ratio * 28.35
    cap_lines = count_lines("Rasm 1. " + str(sub.get("image_caption") or sub.get("title") or ""),
                            size=12)
    return 8.0 + img_h + 4.0 + cap_lines * LINE_12 + 10.0


def _flow_blocks(blocks):
    """blocks: [('h1', text), ('h2', text), ('p', text), ('img', height), ('ref', text)]"""
    lay = _Layout()
    for i, (kind, val) in enumerate(blocks):
        nxt_min = 2 * LINE_14
        if kind == "h1":
            lines = count_lines(val, size=15, bold=True)
            lay.heading(lines * LINE_15 + 12.0, nxt_min)
        elif kind == "h2":
            lines = count_lines(val, size=15, bold=True, first_indent=INDENT)
            h = lines * LINE_15 + 12.0 + 6.0
            lay.heading(h, nxt_min)
        elif kind == "p":
            lines = count_lines(val, first_indent=INDENT)
            lay.para(lines, LINE_14)
        elif kind == "pc":  # abzatssiz (davomi) matn
            lines = count_lines(val)
            lay.para(lines, LINE_14)
        elif kind == "ref":
            lines = count_lines(val, left_indent=21.2)
            lay.para(lines, LINE_14)
        elif kind == "img":
            lay.block(val)
    return lay


def _sub_blocks(sub, with_image=True):
    blocks = [("h2", sub.get("title", ""))]
    img_h = _image_height(sub) if with_image else 0.0
    for i, text in enumerate(sub.get("paras") or []):
        blocks.append(("p", text))
        if i == 0 and img_h:
            blocks.append(("img", img_h))
    return blocks


def section_blocks(data):
    """Hujjat bo'limlari: [(nom, bloklar), ...] (har biri yangi betdan boshlanadi)."""
    sections = []
    sections.append(("intro", [("h1", "Kirish")] + [("p", t) for t in data.get("intro", [])]))
    for ci, ch in enumerate(data.get("chapters", [])):
        blocks = [("h1", ch.get("title", ""))]
        for sub in ch.get("subs", []):
            blocks += _sub_blocks(sub)
        sections.append((f"ch{ci}", blocks))
    sections.append(("concl", [("h1", "Xulosa")] + [("p", t) for t in data.get("conclusion", [])]))
    sections.append(("refs", [("h1", "Foydalanilgan adabiyotlar")]
                     + [("ref", f"{i}. {r}") for i, r in enumerate(data.get("references", []), 1)]))
    return sections


def section_pages(blocks):
    lay = _flow_blocks(blocks)
    return lay.pages, lay.last_page_lines()


def _toc_pages(data):
    """Word mundarijasi (TOC, 1-2 daraja) necha bet egallashini hisoblaydi (kamida 1)."""
    height = LINE_15 + 12.0          # "MUNDARIJA" sarlavhasi
    entries = [(0, "Kirish")]
    for ch in data.get("chapters", []):
        entries.append((0, ch.get("title", "")))
        for sub in ch.get("subs", []):
            entries.append((1, sub.get("title", "")))
    entries += [(0, "Xulosa"), (0, "Foydalanilgan adabiyotlar")]
    for level, text in entries:
        # o'ngda sahifa raqami uchun joy qoldiramiz
        lines = count_lines(text, size=14, left_indent=14.2 if level else 0.0, avail=TEXT_W - 30.0)
        height += lines * LINE_14
    return max(1, int(math.ceil(height / PAGE_H)))


def _front_pages(data, no_title):
    """Titul varaq + reja/mundarija betlari soni."""
    title = 0 if no_title else 1
    mode = (data.get("info") or {}).get("toc_mode")
    plan_mode = data.get("kind") == "mustaqil" and mode != "mundarija"   # reja - har doim 1 bet
    return title + (1 if plan_mode else _toc_pages(data))


def estimate_pages(data, no_title=False):
    """(jami betlar, bo'limlar bo'yicha ma'lumot)."""
    fixed = _front_pages(data, no_title)  # titul + reja/mundarija
    total = fixed
    info = []
    for name, blocks in section_blocks(data):
        pages, fill = section_pages(blocks)
        total += pages
        info.append((name, pages, fill))
    return total, info


# ---------------------------------------------------------------------------
# Moslash: qisqartirish va zaxiradan qo'shish
# ---------------------------------------------------------------------------
def _split_sentences(text):
    parts = re.split(r"(?<=[.!?])\s+", str(text).strip())
    return [p for p in parts if p]


def _chapter_by_name(data, name):
    return data["chapters"][int(name[2:])]


def _total(data, no_title):
    return estimate_pages(data, no_title)[0]


def _pop_paragraph(sub):
    """Kichik bo'limning oxirgi abzatsini zaxiraga o'tkazadi."""
    paras = sub.get("paras") or []
    if len(paras) <= 1:
        return False
    sub.setdefault("reserve", []).append(paras.pop())
    return True


def _trim_sentence(sub):
    """Oxirgi abzatsning oxirgi gapini olib tashlaydi (yaxshi chiqmasa False)."""
    paras = sub.get("paras") or []
    if not paras:
        return False
    sents = _split_sentences(paras[-1])
    if len(sents) <= 2:
        return False
    paras[-1] = " ".join(sents[:-1])
    return True


def _removable_subs(chapter):
    """Eng ko'p abzatsli kichik bo'limlar oldin."""
    subs = [s for s in chapter.get("subs", []) if len(s.get("paras") or []) > 1]
    subs.sort(key=lambda s: -len(s["paras"]))
    return subs


def _shrink_section(data, name, no_title, want_drop):
    """Bo'lim betini 1 taga kamaytirishga urinadi. Muvaffaqiyatli bo'lsa True."""
    if not name.startswith("ch"):
        return False
    ch = _chapter_by_name(data, name)
    base = section_pages(dict(section_blocks(data))[name])[0]
    guard = 0
    while guard < 60:
        guard += 1
        subs = _removable_subs(ch)
        ok = False
        if subs:
            ok = _pop_paragraph(subs[0])
        if not ok:
            ok = any(_trim_sentence(s) for s in ch.get("subs", []))
        if not ok and len(ch.get("subs", [])) > 2:
            ch["subs"].pop()  # juda qisqa bo'lsa - oxirgi kichik bo'limni olib tashlaymiz
            ok = True
        if not ok:
            return False
        if section_pages(dict(section_blocks(data))[name])[0] < base:
            return True
    return False


def _grow_section(data, name, no_title):
    """Bo'lim betini 1 taga oshiradi (zaxira abzatslardan). Bo'lmasa False."""
    if not name.startswith("ch"):
        return False
    ch = _chapter_by_name(data, name)
    base = section_pages(dict(section_blocks(data))[name])[0]
    guard = 0
    while guard < 60:
        guard += 1
        cands = [s for s in ch.get("subs", []) if s.get("reserve")]
        if not cands:
            return False
        cands.sort(key=lambda s: len(s.get("paras") or []))
        sub = cands[0]
        sub["paras"].append(sub["reserve"].pop())
        pages, fill = section_pages(dict(section_blocks(data))[name])
        if pages > base and fill >= 7:
            return True
        if pages > base + 1:
            return True
    return False


def _text_list(data, name):
    """Bo'lim matn ro'yxati (kirish/xulosa uchun) yoki None."""
    if name == "intro":
        return data.get("intro")
    if name == "concl":
        return data.get("conclusion")
    return None


def _trim_list_tail(paras):
    """Abzatslar ro'yxati oxiridan bitta gap (yoki ortiqcha abzats) olib tashlaydi."""
    if not paras:
        return False
    sents = _split_sentences(paras[-1])
    if len(sents) > 2:
        paras[-1] = " ".join(sents[:-1])
        return True
    if len(paras) > 2:
        paras.pop()
        return True
    return False


def _trim_section_tail(data, name):
    paras = _text_list(data, name)
    if paras is not None:
        return _trim_list_tail(paras)
    if name.startswith("ch"):
        ch = _chapter_by_name(data, name)
        for sub in reversed(ch.get("subs", [])):
            if _trim_sentence(sub):
                return True
        for sub in reversed(ch.get("subs", [])):
            if _pop_paragraph(sub):
                return True
    return False


def _edge_fix(data, no_title):
    """
    Bo'lim sahifa chegarasiga juda yaqin tugasa (Word bilan farq qilib +1 bet bo'lib ketmasin):
      - oxirgi betda 25,5 dan ko'p qator - gaplarni olib tashlab 25 gacha tushiramiz;
      - kirish/xulosada 1-5 qatorlik «dumcha» bet - uni olib tashlaymiz.
    """
    changed = False
    for name, pages, fill in estimate_pages(data, no_title)[1]:
        if name == "refs":
            continue
        guard = 0
        cur_pages, cur_fill = pages, fill
        while guard < 12:
            guard += 1
            big = cur_fill > 25.5
            tail = name in ("intro", "concl") and cur_pages > 1 and cur_fill < 6
            if name.startswith("ch") and cur_pages > 1 and cur_fill < 5.0:
                # bobning oxirgi beti 1-4 qatorli «dumcha»: Word'da sig'ib ketishi mumkin - olib tashlaymiz
                if _shrink_section(data, name, no_title, 1):
                    changed = True
                break
            if not (big or tail):
                break
            if not _trim_section_tail(data, name):
                break
            changed = True
            cur_pages, cur_fill = section_pages(dict(section_blocks(data))[name])
    return changed


def _polish(data, no_title):
    """Har bobning oxirgi betini (25 qatorgacha) zaxira matn bilan to'ldiradi: bet soni o'zgarmaydi."""
    for ci, ch in enumerate(data.get("chapters", [])):
        name = f"ch{ci}"
        base_pages, _fill = section_pages(dict(section_blocks(data))[name])
        for _ in range(24):
            cands = [s for s in ch.get("subs", []) if s.get("reserve")]
            if not cands:
                break
            cands.sort(key=lambda s: len(s.get("paras") or []))
            sub = cands[0]
            sents = _split_sentences(sub["reserve"][-1])
            best = None
            for k in range(len(sents), 1, -1):
                sub["paras"].append(" ".join(sents[:k]))
                pages, fill = section_pages(dict(section_blocks(data))[name])
                sub["paras"].pop()
                if pages == base_pages and fill <= 24.5:
                    best = k
                    break
            if best is None:
                break
            sub["paras"].append(" ".join(sents[:best]))
            sub["reserve"].pop()


def fit(data, target, no_title=False):
    """
    Hujjatni aynan `target` betga moslaydi. Natija: (yakuniy bet soni, aniq mos keldimi).
    Qisqartirilgan abzatslar kichik bo'limning "reserve" ro'yxatiga tushadi va kerak bo'lsa qaytariladi.
    """
    target = int(target)
    result = (0, False)
    for _round in range(6):
        _edge_fix(data, no_title)
        total = _total(data, no_title)

        safety = 0
        while total > target and safety < 40:
            safety += 1
            info = [x for x in estimate_pages(data, no_title)[1] if x[0].startswith("ch")]
            info.sort(key=lambda x: x[2])  # oxirgi bet eng kam to'lgan bob oldin
            done = False
            for name, pages, fill in info:
                if pages > 1 and _shrink_section(data, name, no_title, 1):
                    done = True
                    break
            if not done:
                break
            total = _total(data, no_title)

        safety = 0
        while total < target and safety < 40:
            safety += 1
            info = [x for x in estimate_pages(data, no_title)[1] if x[0].startswith("ch")]
            info.sort(key=lambda x: -x[2])
            done = False
            for name, pages, fill in info:
                if _grow_section(data, name, no_title):
                    done = True
                    break
            if not done:
                break
            total = _total(data, no_title)

        # chegaraga yaqin bo'limlar qolmaganini tekshiramiz
        edge_before = _total(data, no_title)
        changed = _edge_fix(data, no_title)
        total = _total(data, no_title)
        result = (total, total == target)
        if total == target and not changed:
            break
        if total == target and edge_before == total:
            break
    if result[1]:
        _polish(data, no_title)
        total = _total(data, no_title)
        result = (total, total == target)
    return result
